---
id: T11
name: Funnel account
aliases:
- interstate funnel
- collection account
evidence_requirements:
- fact: F2
  value: n_senders
  op: '>='
  threshold: 8
- fact: F2
  value: n_sender_banks
  op: '>='
  threshold: 3
- fact: F2
  value: n_receivers
  op: <=
  threshold: 3
requires_evidence: []
sources:
- title: 'FinCEN Advisory FIN-2014-A005, Update on U.S. Currency Restrictions in Mexico: Funnel Accounts and TBML'
  url: https://www.fincen.gov/resources/advisories/fincen-advisory-fin-2014-a005
- title: 'FFIEC BSA/AML Examination Manual, Appendix F: Money Laundering and Terrorist Financing Red Flags'
  url: https://bsaaml.ffiec.gov/manual/Appendices/07
status: approved  # reviewed 2026-12-02
---

# T11 Funnel account

## Definition
Many deposits or payments from different places flow into one account, and the money leaves again through a few large withdrawals or transfers. FinCEN describes this with cash deposits in one area and withdrawals in another.

## Red flags
- many senders at several banks, few receivers
- payments in from many sources, out in a few larger amounts

## What would weaken the hypothesis
- this dataset has no branch or geography, so the location element cannot be checked
- the receivers are the account holder's own legitimate accounts

## What to check next
- check whether senders are unrelated individuals
- check where the few large outflows go
