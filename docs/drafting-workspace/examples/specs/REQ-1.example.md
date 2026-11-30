# REQ-1 — Match invoices on arrival

## Current behaviour

Invoices are recorded by the accounts payable clerks and stay unmatched until the finance ops lead
runs the month-end reconciliation report, which lists every invoice against every open purchase
order.

## Change

Recording an invoice looks for an open purchase order with the same supplier and amount. If exactly
one is found, the invoice is marked as matched straight away and leaves the month-end list.

## Contracts

`Invoice` gains a match status, set when the invoice is recorded:

```ts
type MatchStatus = "matched" | "needs_choice" | "unmatched";

interface Invoice {
  // existing fields unchanged
  matchStatus: MatchStatus;
  matchedPurchaseOrderId: string | null;   // set only when matchStatus is "matched"
  candidatePurchaseOrderIds: string[];     // non-empty only when matchStatus is "needs_choice"
}
```

| Situation | `matchStatus` | Shown on the month-end list |
|-----------|---------------|-----------------------------|
| exactly one open PO with the same supplier and amount | `matched` | no |
| more than one such PO | `needs_choice` | yes, with the candidates |
| none | `unmatched` | yes |

## Acceptance criteria

- **AC-1** Given an open purchase order for supplier A for £1,200, when an invoice from supplier A for £1,200 is recorded, then it is marked as matched.
- **AC-2** Given two open purchase orders that both fit an invoice, when it is recorded, then it is not matched automatically and appears for the finance ops lead to choose.

## Scenarios checked

- S-1 — AC-1, AC-2
