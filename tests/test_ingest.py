from pathlib import Path

import polars as pl
import pytest

from src.ingest import (
    add_usd,
    build_accounts,
    compute_stats,
    derive_fx,
    link_patterns,
    parse_patterns,
    read_trans_csv,
)

FIX = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="module")
def trans() -> pl.DataFrame:
    df = read_trans_csv(FIX / "trans_50.csv")
    fx = derive_fx(df, min_pairs=5)
    return add_usd(df, fx["units_per_usd"])


def test_shape_and_types(trans):
    assert trans.height == 50
    assert trans["ts"].dtype == pl.Datetime("us")
    assert trans["txn_id"].to_list() == list(range(50))
    assert int(trans["is_laundering"].sum()) == 6


def test_account_id_normalises_bank_leading_zeros(trans):
    # "070" and "70" must be the same bank; account id = bank_account
    assert "70_FANIN01" in set(trans["dst"])
    assert "10_USD00000" in set(trans["src"])  # "010" -> "10"
    assert "100_NRM00000" in set(trans["src"])  # "0100" -> "100", not "1"


def test_fx_direct_and_transitive(trans):
    fx = derive_fx(trans, min_pairs=5)
    r = fx["units_per_usd"]
    assert r["US Dollar"] == 1.0
    assert r["Euro"] == pytest.approx(0.85)
    assert r["Yuan"] == pytest.approx(6.8)  # via Euro
    assert fx["missing"] == []


def test_usd_amount(trans):
    eur = trans.filter(pl.col("payment_currency") == "Euro")
    assert eur["amount_usd"].to_list() == pytest.approx([p / 0.85 for p in eur["amount_paid"]])
    assert trans["amount_usd"].null_count() == 0


def test_fx_min_pairs_leaves_currency_missing(trans):
    fx = derive_fx(trans, min_pairs=6)
    assert "Euro" in fx["missing"] and "Yuan" in fx["missing"]


def test_patterns_parse_and_link(trans):
    pats = link_patterns(parse_patterns(FIX / "patterns.txt"), trans)
    assert pats["pattern_id"].n_unique() == 2
    assert sorted(pats.unique("pattern_id")["pattern_type"].to_list()) == ["FAN-IN", "FAN-OUT"]
    assert pats["txn_id"].null_count() == 0  # every pattern txn found in the transactions
    linked = trans.filter(pl.col("txn_id").is_in(pats["txn_id"].implode()))
    assert linked["is_laundering"].min() == 1


def test_accounts(trans):
    acc = build_accounts(trans, FIX / "accounts.csv")
    hub = acc.filter(pl.col("account_id") == "70_FANIN01").row(0, named=True)
    assert (hub["n_in"], hub["n_out"]) == (4, 2)
    assert hub["entity_name"] == "Corporation #1"
    assert acc["account_id"].is_unique().all()


def test_stats(trans):
    s = compute_stats(trans, None)
    assert s["rows"] == 50
    assert s["laundering_count"] == 6
    assert set(s["rows_per_day"]) == {"2022-09-01", "2022-09-02", "2022-09-03"}
    assert sum(v["rows"] for v in s["rows_per_day"].values()) == 50
