import csv
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class JsonOutputTest(unittest.TestCase):
    def run_json(self, *args):
        return subprocess.run(
            [sys.executable, "-m", "llm_cost_fixture_recorder", "--json", *args],
            cwd=ROOT, text=True, capture_output=True,
        )

    def test_budget_failure_keeps_report_parseable_with_csv_sidecar(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            output = Path(temp_dir, "totals.csv")
            proc = self.run_json("examples/calls.csv", "--budget", "0.01", "--model-totals-csv", output)
            self.assertEqual(proc.returncode, 2)
            self.assertEqual(json.loads(proc.stdout)["total_usd"], "0.038000")
            self.assertIn("Budget exceeded", proc.stderr)
            self.assertIn("gpt-4.1-mini", output.read_text(encoding="utf-8"))

    def test_strict_models_failure_keeps_unknown_models_in_report(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            fixture = Path(temp_dir, "calls.csv")
            fixture.write_text("model,prompt_tokens,completion_tokens\nfuture-model,10,5\n", encoding="utf-8")
            proc = self.run_json(fixture, "--strict-models")

        self.assertEqual(proc.returncode, 3)
        self.assertEqual(json.loads(proc.stdout)["unknown_models"], ["future-model"])
        self.assertIn("Unknown model prices: future-model", proc.stderr)

    def test_baseline_failure_keeps_comparison_in_report(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            baseline = Path(temp_dir, "baseline.json")
            baseline.write_text('{"total_usd": "0.03"}', encoding="utf-8")
            proc = self.run_json("examples/calls.csv", "--baseline-json", baseline, "--max-increase", "0.001")

        self.assertEqual(proc.returncode, 8)
        self.assertTrue(json.loads(proc.stdout)["baseline_comparison"]["baseline_exceeded"])
        self.assertIn("Baseline increase exceeded", proc.stderr)

    def test_errors_before_report_leave_stdout_empty(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            missing = Path(temp_dir, "missing")
            for code, message, args in [
                (4, "Could not load prices", ["examples/calls.csv", "--prices-json", missing]),
                (5, "Invalid CSV input", [missing]),
                (6, "Could not write model totals CSV", ["examples/calls.csv", "--model-totals-csv", temp_dir]),
                (7, "Could not load baseline", ["examples/calls.csv", "--baseline-json", missing]),
                (2, "--model-totals-csv", ["examples/calls.csv", "--model-totals-csv", "-"]),
            ]:
                with self.subTest(code=code):
                    proc = self.run_json(*args)
                    self.assertEqual(proc.returncode, code)
                    self.assertEqual(proc.stdout, "")
                    self.assertIn(message, proc.stderr)


class CliExampleTest(unittest.TestCase):
    def test_cli_example(self):
        proc = subprocess.run(['python', '-m', 'llm_cost_fixture_recorder', 'examples/calls.csv', '--budget', '0.05'], cwd=ROOT, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, shell=False)
        code = proc.returncode
        out = proc.stdout
        err = proc.stderr
        self.assertEqual(err, "")
        self.assertEqual(code, 0)
        self.assertIn("Total: $0.038000", out)

    def test_unknown_models_are_reported_in_json(self):
        with tempfile.NamedTemporaryFile("w", newline="", suffix=".csv", delete=False) as csv_file:
            writer = csv.DictWriter(csv_file, fieldnames=["name", "model", "prompt_tokens", "completion_tokens"])
            writer.writeheader()
            writer.writerow({"name": "probe", "model": "future-model", "prompt_tokens": "100", "completion_tokens": "50"})
            csv_path = csv_file.name
        try:
            proc = subprocess.run(['python', '-m', 'llm_cost_fixture_recorder', csv_path, '--json'], cwd=ROOT, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, shell=False)
        finally:
            Path(csv_path).unlink(missing_ok=True)

        self.assertEqual(proc.stderr, "")
        self.assertEqual(proc.returncode, 0)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["unknown_models"], ["future-model"])
        self.assertFalse(payload["calls"][0]["priced"])

    def test_strict_models_fails_on_unknown_model(self):
        with tempfile.NamedTemporaryFile("w", newline="", suffix=".csv", delete=False) as csv_file:
            writer = csv.DictWriter(csv_file, fieldnames=["name", "model", "prompt_tokens", "completion_tokens"])
            writer.writeheader()
            writer.writerow({"name": "probe", "model": "future-model", "prompt_tokens": "100", "completion_tokens": "50"})
            csv_path = csv_file.name
        try:
            proc = subprocess.run(['python', '-m', 'llm_cost_fixture_recorder', csv_path, '--strict-models'], cwd=ROOT, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, shell=False)
        finally:
            Path(csv_path).unlink(missing_ok=True)

        self.assertEqual(proc.stderr, "")
        self.assertEqual(proc.returncode, 3)
        self.assertIn("Unknown model prices: future-model", proc.stdout)

    def test_custom_prices_json_prices_new_models(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            csv_path = Path(temp_dir, "calls.csv")
            price_path = Path(temp_dir, "prices.json")
            with csv_path.open("w", newline="", encoding="utf-8") as csv_file:
                writer = csv.DictWriter(csv_file, fieldnames=["name", "model", "prompt_tokens", "completion_tokens"])
                writer.writeheader()
                writer.writerow({"name": "probe", "model": "future-model", "prompt_tokens": "1000000", "completion_tokens": "500000"})
            price_path.write_text(json.dumps({"future-model": {"input_per_million": "2.00", "output_per_million": "4.00"}}), encoding="utf-8")

            proc = subprocess.run(['python', '-m', 'llm_cost_fixture_recorder', str(csv_path), '--prices-json', str(price_path), '--strict-models', '--json'], cwd=ROOT, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, shell=False)

        self.assertEqual(proc.stderr, "")
        self.assertEqual(proc.returncode, 0)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["total_usd"], "4.000000")
        self.assertEqual(payload["unknown_models"], [])
        self.assertTrue(payload["calls"][0]["priced"])

    def test_bad_prices_json_returns_configuration_error(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as price_file:
            price_file.write('{"future-model": {"input_per_million": "oops", "output_per_million": "4"}}')
            price_path = price_file.name
        try:
            proc = subprocess.run(['python', '-m', 'llm_cost_fixture_recorder', 'examples/calls.csv', '--prices-json', price_path], cwd=ROOT, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, shell=False)
        finally:
            Path(price_path).unlink(missing_ok=True)

        self.assertEqual(proc.stderr, "")
        self.assertEqual(proc.returncode, 4)
        self.assertIn("Could not load prices", proc.stdout)

    def test_warn_budget_reports_without_failing(self):
        proc = subprocess.run(['python', '-m', 'llm_cost_fixture_recorder', 'examples/calls.csv', '--warn-budget', '0.01'], cwd=ROOT, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, shell=False)

        self.assertEqual(proc.stderr, "")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("Budget warning: 0.038000 > 0.01", proc.stdout)

    def test_warn_budget_is_included_in_json(self):
        proc = subprocess.run(['python', '-m', 'llm_cost_fixture_recorder', 'examples/calls.csv', '--warn-budget', '0.01', '--json'], cwd=ROOT, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, shell=False)

        self.assertEqual(proc.stderr, "")
        self.assertEqual(proc.returncode, 0)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["warn_budget_usd"], "0.010000")
        self.assertTrue(payload["warn_budget_exceeded"])

    def test_missing_required_csv_column_reports_input_error(self):
        with tempfile.NamedTemporaryFile("w", newline="", suffix=".csv", delete=False) as csv_file:
            writer = csv.DictWriter(csv_file, fieldnames=["name", "model", "prompt_tokens"])
            writer.writeheader()
            writer.writerow({"name": "probe", "model": "gpt-4.1-mini", "prompt_tokens": "100"})
            csv_path = csv_file.name
        try:
            proc = subprocess.run(['python', '-m', 'llm_cost_fixture_recorder', csv_path], cwd=ROOT, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, shell=False)
        finally:
            Path(csv_path).unlink(missing_ok=True)

        self.assertEqual(proc.stderr, "")
        self.assertEqual(proc.returncode, 5)
        self.assertIn("Invalid CSV input: missing required columns: completion_tokens", proc.stdout)

    def test_invalid_token_value_reports_row_number(self):
        with tempfile.NamedTemporaryFile("w", newline="", suffix=".csv", delete=False) as csv_file:
            writer = csv.DictWriter(csv_file, fieldnames=["name", "model", "prompt_tokens", "completion_tokens"])
            writer.writeheader()
            writer.writerow({"name": "probe", "model": "gpt-4.1-mini", "prompt_tokens": "many", "completion_tokens": "50"})
            csv_path = csv_file.name
        try:
            proc = subprocess.run(['python', '-m', 'llm_cost_fixture_recorder', csv_path], cwd=ROOT, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, shell=False)
        finally:
            Path(csv_path).unlink(missing_ok=True)

        self.assertEqual(proc.stderr, "")
        self.assertEqual(proc.returncode, 5)
        self.assertIn("Invalid CSV input: row 2 has invalid prompt_tokens value: many", proc.stdout)

    def test_non_finite_token_values_are_rejected(self):
        for value in ("NaN", "Infinity", "-Infinity"):
            with self.subTest(value=value), tempfile.NamedTemporaryFile("w", newline="", suffix=".csv", delete=False) as csv_file:
                writer = csv.DictWriter(csv_file, fieldnames=["name", "model", "prompt_tokens", "completion_tokens"])
                writer.writeheader()
                writer.writerow({"name": "probe", "model": "gpt-4.1-mini", "prompt_tokens": value, "completion_tokens": "50"})
                csv_path = csv_file.name
            try:
                proc = subprocess.run(['python', '-m', 'llm_cost_fixture_recorder', csv_path], cwd=ROOT, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, shell=False)
            finally:
                Path(csv_path).unlink(missing_ok=True)

            self.assertEqual(proc.stderr, "")
            self.assertEqual(proc.returncode, 5)
            self.assertIn(f"Invalid CSV input: row 2 has invalid prompt_tokens value: {value}", proc.stdout)

    def test_json_includes_model_totals(self):
        proc = subprocess.run(['python', '-m', 'llm_cost_fixture_recorder', 'examples/calls.csv', '--json'], cwd=ROOT, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, shell=False)

        self.assertEqual(proc.stderr, "")
        self.assertEqual(proc.returncode, 0)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["model_totals"], [
            {"model": "claude-sonnet-4", "prompt_tokens": "5000", "completion_tokens": "1000", "cost_usd": "0.030000", "priced": True},
            {"model": "gpt-4.1-mini", "prompt_tokens": "12000", "completion_tokens": "2000", "cost_usd": "0.008000", "priced": True},
        ])

    def test_text_output_includes_model_totals_when_multiple_models_exist(self):
        proc = subprocess.run(['python', '-m', 'llm_cost_fixture_recorder', 'examples/calls.csv'], cwd=ROOT, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, shell=False)

        self.assertEqual(proc.stderr, "")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("By model:", proc.stdout)
        self.assertIn("- gpt-4.1-mini: $0.008000 (12000 prompt, 2000 completion tokens)", proc.stdout)


    def test_model_totals_csv_writes_report_file(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            output_path = Path(temp_dir, "model-totals.csv")
            proc = subprocess.run(['python', '-m', 'llm_cost_fixture_recorder', 'examples/calls.csv', '--model-totals-csv', str(output_path)], cwd=ROOT, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, shell=False)

            self.assertEqual(proc.stderr, "")
            self.assertEqual(proc.returncode, 0)
            rows = list(csv.DictReader(output_path.read_text(encoding="utf-8").splitlines()))

        self.assertEqual(rows[0], {"model": "claude-sonnet-4", "prompt_tokens": "5000", "completion_tokens": "1000", "cost_usd": "0.030000", "priced": "True"})
        self.assertIn("Total: $0.038000", proc.stdout)

    def test_model_totals_csv_dash_appends_csv_to_stdout(self):
        proc = subprocess.run(['python', '-m', 'llm_cost_fixture_recorder', 'examples/calls.csv', '--model-totals-csv', '-'], cwd=ROOT, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, shell=False)

        self.assertEqual(proc.stderr, "")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("model,prompt_tokens,completion_tokens,cost_usd,priced", proc.stdout)
        self.assertIn("gpt-4.1-mini,12000,2000,0.008000,True", proc.stdout)

    def test_markdown_output_is_review_ready(self):
        proc = subprocess.run(['python', '-m', 'llm_cost_fixture_recorder', 'examples/calls.csv', '--warn-budget', '0.01', '--markdown'], cwd=ROOT, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, shell=False)

        self.assertEqual(proc.stderr, "")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("## LLM Fixture Cost Report", proc.stdout)
        self.assertIn("**Total:** $0.038000", proc.stdout)
        self.assertIn("| Name | Model | Cost | Pricing |", proc.stdout)
        self.assertIn("### By model", proc.stdout)
        self.assertIn("Budget warning: 0.038000 > 0.010000", proc.stdout)

    def test_baseline_json_reports_delta_without_failing(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            baseline_path = Path(temp_dir, "baseline.json")
            baseline_path.write_text(json.dumps({"total_usd": "0.030000"}), encoding="utf-8")
            proc = subprocess.run(['python', '-m', 'llm_cost_fixture_recorder', 'examples/calls.csv', '--baseline-json', str(baseline_path), '--json'], cwd=ROOT, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, shell=False)

        self.assertEqual(proc.stderr, "")
        self.assertEqual(proc.returncode, 0)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["baseline_comparison"]["baseline_total_usd"], "0.030000")
        self.assertEqual(payload["baseline_comparison"]["delta_usd"], "0.008000")
        self.assertEqual(payload["baseline_comparison"]["delta_percent"], "26.67")

    def test_max_increase_fails_when_baseline_delta_is_too_large(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            baseline_path = Path(temp_dir, "baseline.json")
            baseline_path.write_text(json.dumps({"total_usd": "0.030000"}), encoding="utf-8")
            proc = subprocess.run(['python', '-m', 'llm_cost_fixture_recorder', 'examples/calls.csv', '--baseline-json', str(baseline_path), '--max-increase', '0.001'], cwd=ROOT, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, shell=False)

        self.assertEqual(proc.stderr, "")
        self.assertEqual(proc.returncode, 8)
        self.assertIn("Baseline increase exceeded: 0.008000 > 0.001000", proc.stdout)

    def test_bad_baseline_json_returns_configuration_error(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as baseline_file:
            baseline_file.write('{"not_total": "0.01"}')
            baseline_path = baseline_file.name
        try:
            proc = subprocess.run(['python', '-m', 'llm_cost_fixture_recorder', 'examples/calls.csv', '--baseline-json', baseline_path], cwd=ROOT, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, shell=False)
        finally:
            Path(baseline_path).unlink(missing_ok=True)

        self.assertEqual(proc.stderr, "")
        self.assertEqual(proc.returncode, 7)
        self.assertIn("Could not load baseline", proc.stdout)

if __name__ == "__main__":
    unittest.main()
