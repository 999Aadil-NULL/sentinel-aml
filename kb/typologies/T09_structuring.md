---
id: T09
name: Structuring (threshold avoidance)
aliases:
- smurfing
- splitting below threshold
evidence_requirements:
- fact: F1
  value: n_out
  op: '>='
  threshold: 3
requires_evidence:
- struct_count
sources:
- title: 'FFIEC BSA/AML Examination Manual, Appendix F: Money Laundering and Terrorist Financing Red Flags'
  url: https://bsaaml.ffiec.gov/manual/Appendices/07
status: approved  # reviewed 2026-12-02
---

# T09 Structuring (threshold avoidance)

## Definition
Transactions are deliberately kept just under a reporting threshold, often by splitting one amount into several. In the US the cash reporting threshold is 10,000 USD.

## Red flags
- several transactions just below the threshold on the same or nearby days
- use of several branches, accounts or people for the pieces

## What would weaken the hypothesis
- amounts are not clustered below the threshold
- payments are non-cash formats where the threshold does not apply

## What to check next
- count transactions between 8,000 and 10,000 USD (needs a fact the evidence does not yet have)
