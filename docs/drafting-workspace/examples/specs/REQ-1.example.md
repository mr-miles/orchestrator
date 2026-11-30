# REQ-1 — Match invoices on arrival

## Current behaviour

Invoices are recorded by the accounts payable clerks and stay unmatched until the finance ops lead
runs the month-end reconciliation report, which lists every invoice against every open purchase
order.

## Change

Recording an invoice looks for an open purchase order with the same supplier and amount. If exactly
one is found, the invoice is marked as matched straight away and leaves the month-end list.

## Acceptance criteria

- **AC-1** Given an open purchase order for supplier A for £1,200, when an invoice from supplier A for £1,200 is recorded, then it is marked as matched.
- **AC-2** Given two open purchase orders that both fit an invoice, when it is recorded, then it is not matched automatically and appears for the finance ops lead to choose.

## Scenarios checked

- S-1 — AC-1, AC-2
