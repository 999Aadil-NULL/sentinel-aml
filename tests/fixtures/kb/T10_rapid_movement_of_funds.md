---
id: T10
name: Rapid movement of funds (pass-through)
aliases:
- pass-through
- flow-through
evidence_requirements:
- fact: F3
  value: flag_no_pass_through
  op: ==
  threshold: 0
- fact: F3
  value: out_pct_of_in
  op: '>='
  threshold: 90
- fact: F3
  value: in_2d_usd
  op: '>='
  threshold: 1000000
requires_evidence: []
sources:
- title: 'FFIEC BSA/AML Examination Manual, Appendix F: Money Laundering and Terrorist Financing Red Flags'
  url: https://bsaaml.ffiec.gov/manual/Appendices/07
- title: FATF (2018), Professional Money Laundering
  url: https://www.fatf-gafi.org/en/publications/Methodsandtrends/Professional-money-laundering.html
status: approved  # reviewed 2026-12-02
---

# T10 Rapid movement of funds (pass-through)

## Definition
Money arrives and most of it leaves again within a day or two, so the account holds little balance. The account acts as a conduit rather than a place where money is used.

## Red flags
- outflows of roughly 90% or more of inflows within two days
- outgoing payments to different parties than the incoming ones
- large amounts relative to the account's usual activity

## What would weaken the hypothesis
- outflows are much larger than inflows (F3 says funds did not pass through)
- outflows are routine payments of the account's own obligations

## What to check next
- match incoming to outgoing payments by amount and time
- check who the money goes to (two-hop flow)
