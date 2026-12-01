---
id: T07
name: Stack (layered bipartite)
aliases:
- multi-layer transfer
evidence_requirements:
- fact: F2
  value: n_receivers
  op: '>='
  threshold: 2
- fact: F9
  value: n_forwarding
  op: '>='
  threshold: 2
- fact: F9
  value: n_second_hop
  op: '>='
  threshold: 2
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

# T07 Stack (layered bipartite)

## Definition
A bipartite pattern with an extra layer: money moves from input accounts to a middle layer and then to output accounts. Each layer adds distance from the source.

## Red flags
- receivers of this account pay on to a further set of accounts within a short time

## What would weaken the hypothesis
- the onward layer is absent

## What to check next
- two-hop flow, then repeat for the next layer
