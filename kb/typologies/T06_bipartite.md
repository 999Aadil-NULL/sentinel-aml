---
id: T06
name: Bipartite (many-to-many)
aliases:
- many-to-many transfer
evidence_requirements:
- fact: F2
  value: n_senders
  op: '>='
  threshold: 2
- fact: F2
  value: n_receivers
  op: '>='
  threshold: 2
- fact: F9
  value: n_forwarding
  op: '>='
  threshold: 2
requires_evidence:
- two_hop_flow
sources:
- title: Altman et al. (2023), Realistic Synthetic Financial Transactions for Anti-Money Laundering Models (NeurIPS
    Datasets and Benchmarks), Section 3.2 and Figure 2
  url: https://arxiv.org/abs/2306.16424
status: approved 2026-12-02; F9 requirements added 2026-12-02, pending review
---

# T06 Bipartite (many-to-many)

## Definition
A set of input accounts pays a set of output accounts, all controlled by the same party. Seen from one account it looks like ordinary in and out activity; the pattern only shows across the group.

## Red flags
- the account's senders and receivers also transact with each other's counterparts

## What would weaken the hypothesis
- no shared counterparties across the group

## What to check next
- two-hop flow over the senders and receivers
