# Requirements: fewer unmatched invoices at month-end

## REQ-1 — Match invoices on arrival

### Statement

When an invoice is recorded, it is matched to an open purchase order for the same supplier and
amount, and marked as matched without manual steps.

### From

- O-2
- S-1
- IN-1

### Priority

Must

## REQ-2 — Ask the budget holder about unmatched invoices

### Statement

An invoice with no matching purchase order is sent to the purchase's budget holder for
confirmation on the day it is recorded.

### From

- S-2
- IN-2

### Priority

Must

## REQ-3 — Show amount differences

### Statement

When an invoice matches a purchase order's supplier but not its amount, the finance ops lead sees
both amounts and the difference.

### From

- S-3
- O-1

### Priority

Should
