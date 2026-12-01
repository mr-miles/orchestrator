# Requirements: fewer unmatched invoices at month-end

## REQ-1 — Match invoices on arrival

### Statement

When an invoice is recorded, it is matched to an open purchase order for the same supplier and
amount, and marked as matched without manual steps.

### From

- O-1
- S-1
- IN-1

### Priority

Must

## REQ-2 — Send invoices with no purchase order to the budget holder

### Statement

An invoice with no matching purchase order is sent to the purchase's budget holder for
confirmation on the day it is recorded.

### From

- O-2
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
- IN-3

### Priority

Should

### Notes

The intent doesn't say who sees the amounts; the finance ops lead was confirmed in the
requirements interview.
