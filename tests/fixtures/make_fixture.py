"""Generate the 50-row HI-Small-format fixture (deterministic). Run: python tests/fixtures/make_fixture.py

Layout (known answers used by tests):
- 5 USD->Euro txns at 0.85 EUR/USD          -> Euro rate 0.85
- 5 Euro->Yuan txns at 8 Yuan/EUR           -> Yuan rate 6.8 (transitive, never paired with USD)
- 4 laundering FAN-IN txns into 070/FANIN01 on 2022/09/02 (one pattern block)
- 2 laundering FAN-OUT txns from 070/FANIN01 on 2022/09/02 (second pattern block)
- 34 ordinary USD txns spread over 2022/09/01..03
Total 50 rows, 6 laundering.
"""

from pathlib import Path

HERE = Path(__file__).parent
HEADER = (
    "Timestamp,From Bank,Account,To Bank,Account,Amount Received,Receiving Currency,"
    "Amount Paid,Payment Currency,Payment Format,Is Laundering"
)


def row(ts, fb, fa, tb, ta, recv, rcur, paid, pcur, fmt, lab):
    return f"{ts},{fb},{fa},{tb},{ta},{recv:.2f},{rcur},{paid:.2f},{pcur},{fmt},{lab}"


def build() -> tuple[list[str], list[str], list[str]]:
    rows: list[str] = []
    for i in range(5):
        rows.append(row(f"2022/09/01 0{i}:10", "010", f"USD{i:05d}", "0220", f"EUR{i:05d}",
                        85.0 * (i + 1), "Euro", 100.0 * (i + 1), "US Dollar", "Wire", 0))  # fmt: skip
    for i in range(5):
        rows.append(row(f"2022/09/01 1{i}:20", "0220", f"EUR{i:05d}", "0330", f"CNY{i:05d}",
                        800.0 * (i + 1), "Yuan", 100.0 * (i + 1), "Euro", "Wire", 0))  # fmt: skip
    fanin = []
    for i in range(4):
        fanin.append(row(f"2022/09/02 0{i + 1}:00", "011", f"SND{i:05d}", "070", "FANIN01",
                         9500.0, "US Dollar", 9500.0, "US Dollar", "ACH", 1))  # fmt: skip
    fanout = []
    for i in range(2):
        fanout.append(row(f"2022/09/02 2{i}:30", "070", "FANIN01", "012", f"RCV{i:05d}",
                          18000.0, "US Dollar", 18000.0, "US Dollar", "Cheque", 1))  # fmt: skip
    rows += fanin + fanout
    for i in range(34):
        day = 1 + i % 3
        rows.append(row(f"2022/09/0{day} {i % 24:02d}:45", "0100", f"NRM{i:05d}", "0200", f"NRM{i + 1:05d}",
                        50.0 + i, "US Dollar", 50.0 + i, "US Dollar", "Credit Card", 0))  # fmt: skip
    assert len(rows) == 50
    return rows, fanin, fanout


def main() -> None:
    rows, fanin, fanout = build()
    (HERE / "trans_50.csv").write_text(HEADER + "\n" + "\n".join(rows) + "\n", encoding="utf-8")
    pat = [
        "BEGIN LAUNDERING ATTEMPT - FAN-IN:  Max 4-degree Fan-In", *fanin, "END LAUNDERING ATTEMPT - FAN-IN", "",
        "BEGIN LAUNDERING ATTEMPT - FAN-OUT:  Max 2-degree Fan-Out", *fanout, "END LAUNDERING ATTEMPT - FAN-OUT",
    ]  # fmt: skip
    (HERE / "patterns.txt").write_text("\n".join(pat) + "\n", encoding="utf-8")
    acc = ["Bank Name,Bank ID,Account Number,Entity ID,Entity Name", "Bank #70,070,FANIN01,E1,Corporation #1"]
    (HERE / "accounts.csv").write_text("\n".join(acc) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
