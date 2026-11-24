from __future__ import annotations

from pathlib import Path

import pytest

from app.agent.code_runner import CodeError, run_code, validate_code


def test_accepts_a_normal_analysis() -> None:
    validate_code("summary = df.describe()\nresult_tables['Summary'] = summary\nprint('ok')\n")


@pytest.mark.parametrize(
    "code",
    [
        "import os\nos.system('whoami')",
        "open('secret.txt').read()",
        "df.to_csv('leak.csv')",
        "eval('2 + 2')",
        "x = df.__class__",
    ],
)
def test_rejects_unsafe_code(code: str) -> None:
    with pytest.raises(CodeError):
        validate_code(code)


def test_runs_code_and_collects_tables_and_charts(tmp_path: Path) -> None:
    csv_path = tmp_path / "data.csv"
    csv_path.write_text("value,group\n1,a\n2,a\n3,b\n4,b\n", encoding="utf-8")
    output_dir = tmp_path / "charts"

    result = run_code(
        code=(
            "result_tables['Summary'] = df.groupby('group')['value'].mean().reset_index()\n"
            "fig, ax = plt.subplots(figsize=(4, 3))\n"
            "ax.hist(df['value'])\n"
            "fig.savefig(OUTPUT_DIR / 'hist.png', bbox_inches='tight', dpi=100)\n"
            "plt.close(fig)\n"
            "print('Created a summary and one chart.')\n"
        ),
        dataset_path=csv_path,
        date_columns=[],
        output_dir=output_dir,
        chart_prefix="/charts",
        timeout=30,
    )

    assert result.success is True, result.error
    assert result.tables[0].name == "Summary"
    assert result.tables[0].rows[0]["group"] == "a"
    assert result.charts == ["/charts/hist.png"]
    assert "Created a summary" in result.stdout
    assert (output_dir / "hist.png").exists()
