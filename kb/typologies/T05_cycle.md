---
id: T05
name: Cycle (round-tripping)
aliases:
- round trip
- loop
evidence_requirements:
- fact: F1
  value: n_out
  op: '>='
  threshold: 1
- fact: F9
  value: n_return
  op: '>='
  threshold: 1
requires_evidence:
- two_hop_flow
sources:
- title: Altman et al. (2023), Realistic Synthetic Financial Transactions for Anti-Money Laundering Models (NeurIPS
    Datasets and Benchmarks), Section 3.2 and Figure 2
  url: https://arxiv.org/abs/2306.16424
- title: FATF (2018), Professional Money Laundering
  url: https://www.fatf-gafi.org/en/publications/Methodsandtrends/Professional-money-laundering.html
status: approved 2026-12-02; F9 requirements added 2026-12-02, pending review
---

# T05 Cycle (round-tripping)

## Definition
Money leaves an account, passes through one or more other accounts and comes back to where it started. Round-tripping can make funds look like they came from a third party.

## Red flags
- an onward path from this account's receivers leads back to this account
- amounts shrink only slightly at each step (fees)

## What would weaken the hypothesis
- no onward path returns to the origin within the window

## What to check next
- two-hop flow: does money from this account come back to it?
