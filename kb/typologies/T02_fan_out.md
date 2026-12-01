---
id: T02
name: Fan-out (dispersal)
aliases:
- scatter
- distribution
- one-to-many
evidence_requirements:
- fact: F2
  value: n_receivers
  op: '>='
  threshold: 8
- fact: F1
  value: n_out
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

# T02 Fan-out (dispersal)

## Definition
One account sends money to many different accounts in a short period. Dispersal breaks a large sum into many smaller payments, making it harder to follow and to link back.

## Red flags
- many distinct receivers in one day, often at many banks
- outgoing payments of similar size, or round amounts
- receivers that are new counterparties for this account
- the dispersed money arrived shortly before (see T03, T10)

## What would weaken the hypothesis
- the account is a payer by nature (payroll, supplier payments, benefits)
- receivers are established, repeat counterparties
- the volume matches the customer's profile

## What to check next
- check whether receivers move the money on again (two-hop flow)
- check whether receivers share owners, addresses or devices
- compare with the account's usual receiver count (F7)
