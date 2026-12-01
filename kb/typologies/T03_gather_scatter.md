---
id: T03
name: Gather-scatter (collect then disperse)
aliases:
- fan-in/fan-out hub
- hub
evidence_requirements:
- fact: F2
  value: n_senders
  op: '>='
  threshold: 5
- fact: F2
  value: n_receivers
  op: '>='
  threshold: 5
- fact: F3
  value: flag_no_pass_through
  op: ==
  threshold: 0
requires_evidence: []
sources:
- title: Altman et al. (2023), Realistic Synthetic Financial Transactions for Anti-Money Laundering Models (NeurIPS
    Datasets and Benchmarks), Section 3.2 and Figure 2
  url: https://arxiv.org/abs/2306.16424
- title: FATF (2018), Professional Money Laundering
  url: https://www.fatf-gafi.org/en/publications/Methodsandtrends/Professional-money-laundering.html
- title: 'FFIEC BSA/AML Examination Manual, Appendix F: Money Laundering and Terrorist Financing Red Flags'
  url: https://bsaaml.ffiec.gov/manual/Appendices/07
status: approved  # reviewed 2026-12-02
---

# T03 Gather-scatter (collect then disperse)

## Definition
One account both collects from many senders and pays out to many receivers, with most of what came in going out again. The account acts as a hub that mixes many sources before redistributing them.

## Red flags
- many senders and many receivers on the same day
- outflows close to inflows over one to two days
- little balance left in the account

## What would weaken the hypothesis
- outflows far larger than inflows (F3 says funds did not pass through): the money came from elsewhere, so this is not a simple hub
- a legitimate intermediary business with matching profile

## What to check next
- trace a sample of senders to receivers (two-hop flow)
- check whether the hub is new or recently changed behaviour (F5, F7)
