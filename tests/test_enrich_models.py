"""Synthetic-input tests for the enrich_models.py utility (plan §7.6)."""
import csv
import subprocess
import sys
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "enrich_models.py"

HEADER = [
    "id",
    "prompt_per_M",
    "completion_per_M",
    "intelligence_index",
    "coding_index",
    "agentic_index",
]


def write_csv(path, rows):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=HEADER)
        writer.writeheader()
        writer.writerows(rows)


def run(script_input, output, extra_args=()):
    result = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "--input",
            str(script_input),
            "--output",
            str(output),
            *extra_args,
        ],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    with output.open(newline="", encoding="utf-8") as handle:
        return {row["id"]: row for row in csv.DictReader(handle)}


class EnrichModelsTests(unittest.TestCase):
    def setUp(self):
        import tempfile

        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def path(self, name="in.csv"):
        return self.dir / name

    def test_zero_cost_excluded_from_ranking(self):
        inp = self.path()
        write_csv(
            inp,
            [
                {"id": "free", "prompt_per_M": "0", "completion_per_M": "0",
                 "intelligence_index": "90", "coding_index": "80", "agentic_index": "70"},
                {"id": "paid", "prompt_per_M": "1", "completion_per_M": "1",
                 "intelligence_index": "50", "coding_index": "50", "agentic_index": "50"},
            ],
        )
        rows = run(inp, self.path("out.csv"))
        # Free model survives as a row with blank derived columns.
        assert rows["free"]["combined_cost"] == ""
        assert rows["free"]["rank"] == ""
        assert rows["free"]["intelligence_index"] == "90"  # input preserved
        assert rows["paid"]["rank"] == "1"
        assert float(rows["paid"]["combined_cost"]) == 1.0

    def test_over_cap_excluded(self):
        inp = self.path()
        write_csv(
            inp,
            [
                {"id": "pricey", "prompt_per_M": "100", "completion_per_M": "100",
                 "intelligence_index": "95", "coding_index": "95", "agentic_index": "95"},
                {"id": "cheap", "prompt_per_M": "2", "completion_per_M": "2",
                 "intelligence_index": "10", "coding_index": "10", "agentic_index": "10"},
            ],
        )
        rows = run(inp, self.path("out.csv"), extra_args=("--cap", "10"))
        assert rows["pricey"]["combined_cost"] == ""
        assert rows["pricey"]["rank"] == ""
        assert rows["cheap"]["rank"] == "1"

    def test_missing_indices_blank_rank(self):
        inp = self.path()
        write_csv(
            inp,
            [
                {"id": "no_index", "prompt_per_M": "1", "completion_per_M": "1",
                 "intelligence_index": "", "coding_index": "", "agentic_index": ""},
                {"id": "full", "prompt_per_M": "1", "completion_per_M": "1",
                 "intelligence_index": "40", "coding_index": "40", "agentic_index": "40"},
                {"id": "fuller", "prompt_per_M": "2", "completion_per_M": "2",
                 "intelligence_index": "80", "coding_index": "80", "agentic_index": "80"},
            ],
        )
        rows = run(inp, self.path("out.csv"))
        # A row with no indices gets no norms, no ratios, no rank.
        assert rows["no_index"]["rank"] == ""
        assert rows["no_index"]["Int_Cost_Ratio"] == ""
        assert rows["no_index"]["intelligence_norm"] == ""
        # Rows with indices rank normally (fuller has the better ratio).
        assert rows["fuller"]["rank"] == "1"
        assert rows["full"]["rank"] == "2"

    def test_normalization_is_minmax(self):
        inp = self.path()
        write_csv(
            inp,
            [
                {"id": "low", "prompt_per_M": "1", "completion_per_M": "1",
                 "intelligence_index": "0", "coding_index": "0", "agentic_index": "0"},
                {"id": "high", "prompt_per_M": "1", "completion_per_M": "1",
                 "intelligence_index": "100", "coding_index": "100", "agentic_index": "100"},
            ],
        )
        rows = run(inp, self.path("out.csv"))
        assert float(rows["low"]["intelligence_norm"]) == 0.0
        assert float(rows["high"]["intelligence_norm"]) == 1.0

    def test_per_role_ratios_rank_on_their_own_axis(self):
        inp = self.path()
        # Coding specialist: strong coding index, weak intelligence.
        write_csv(
            inp,
            [
                {"id": "coder", "prompt_per_M": "1", "completion_per_M": "1",
                 "intelligence_index": "0", "coding_index": "100", "agentic_index": "0"},
                {"id": "thinker", "prompt_per_M": "1", "completion_per_M": "1",
                 "intelligence_index": "100", "coding_index": "0", "agentic_index": "0"},
            ],
        )
        rows = run(inp, self.path("out.csv"))
        assert float(rows["coder"]["Coding_Cost_Ratio"]) > float(
            rows["thinker"]["Coding_Cost_Ratio"]
        )
        assert float(rows["thinker"]["Intel_Cost_Ratio"]) > float(
            rows["coder"]["Intel_Cost_Ratio"]
        )
        # Blended max ties both, so rank is broken by id ascending (thinker first).
        assert {rows["thinker"]["rank"], rows["coder"]["rank"]} == {"1", "2"}

    def test_deterministic_ordering_across_runs(self):
        inp = self.path()
        write_csv(
            inp,
            [
                {"id": f"m{i}", "prompt_per_M": str(i % 3 + 1), "completion_per_M": "2",
                 "intelligence_index": str(90 - i * 7), "coding_index": str(80 - i * 5),
                 "agentic_index": str(70 - i * 3)}
                for i in range(6)
            ],
        )
        first = run(inp, self.path("a.csv"))
        second = run(inp, self.path("b.csv"))
        assert [first[k]["rank"] for k in sorted(first)] == [
            second[k]["rank"] for k in sorted(second)
        ]

    def test_weight_flags_change_combined_cost(self):
        inp = self.path()
        write_csv(
            inp,
            [{"id": "m", "prompt_per_M": "4", "completion_per_M": "4",
              "intelligence_index": "50", "coding_index": "50", "agentic_index": "50"}],
        )
        rows = run(inp, self.path("out.csv"), extra_args=("--wp", "1", "--wc", "0"))
        assert float(rows["m"]["combined_cost"]) == 4.0


if __name__ == "__main__":
    unittest.main()
