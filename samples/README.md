# Sample data

Realistic-shaped CSVs for exercising Phase 1 without waiting on the client's real POS export.

Upload them from the operator console → **Data imports**, in this order:

1. `products.csv` — the catalogue. Import this first: inventory and sales rows are matched to products
   by SKU, so anything imported before its product exists is reported as an unknown-SKU error.
2. `inventory.csv` — one stock snapshot per SKU.
3. `sales.csv` — a week of per-day sales.

Then open **Products** and you should see margin, stock bands, and movement classes populated. The
data is shaped to produce a spread worth looking at:

| Behaviour    | SKU                                | Why                                             |
| ------------ | ---------------------------------- | ----------------------------------------------- |
| Fast mover   | `WH-BOU-750`                       | 28 units in a week                              |
| Low stock    | `WH-RYE-750`                       | 4 on hand and selling                           |
| Overstocked  | `RM-AGE-750`, `GN-LON-750`         | Deep stock, almost no movement                  |
| Out of stock | `WH-JAP-750`                       | 0 on hand                                       |
| No data      | any SKU absent from the sales file | New products are `unknown` / `dead`, not hidden |

Things worth trying, because they are the behaviours that matter in production:

- **Upload the same file twice.** The second import reports "already imported" and changes nothing.
- **Edit one number and re-upload.** That _is_ new data, so it imports — inventory snapshots are an
  append-only history, and a re-imported sales period updates rather than double-counting.
- **Break a row** (put `abc` in a quantity, or an unknown SKU) and re-upload. The good rows still
  import; the bad ones are listed with the row number and the reason.
