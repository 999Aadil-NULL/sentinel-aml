---
id: T01
name: Fan-in (aggregation)
aliases:
- gathering
- collection
- many-to-one
evidence_requirements:
- fact: F2
  value: n_senders
  op: '>='
  threshold: 8
- fact: F1
  value: n_in
  op: '>='
  threshold: 8
requires_evidence: []
sources:
- title: Altman et al. (2023), Realistic Synthetic Financial Transactions for Anti-Money Laundering Models (NeurIPS
    Datasets and Benchmarks), Section 3.2 and Figure 2
  url: https://arxiv.org/abs/2306.16424
- title: 'FFIEC BSA/AML Examination Manual, Appendix F: Money Laundering and Terrorist Financing Red Flags'
  url: https://bsaaml.ffiec.gov/manual/Appendices/07
- title: FATF (2018), Professional Money Laundering
  url: https://www.fatf-gafi.org/en/publications/Methodsandtrends/Professional-money-laundering.html
status: approved  # reviewed 2026-12-02
---

# T01 Fan-in (aggregation)

## Definition
Many different accounts send money to one account in a short period. Splitting the funds across many senders keeps each payment small and spreads the trail; the receiving account then holds or moves the combined amount.

## Red flags
- many distinct senders in one day, often at many different banks
- incoming payments of similar size or in a short burst
- senders with no obvious business link to the receiver
- the collected balance is moved on soon after (see T03, T10)

## What would weaken the hypothesis
- the account is a known collection business (payroll processor, marketplace, landlord, utility)
- the senders are long-standing, repeat counterparties
- the inflow pattern matches the customer's expected activity

## What to check next
- check the senders' own alert history and whether they share owners or addresses
- compare today's sender count with the account's usual level (F7 peer deviation)
- follow where the collected money goes next
