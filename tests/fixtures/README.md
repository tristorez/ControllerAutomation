# Saved readings for the tests

`readings/` holds the AI reader's saved answers for September's six scanned or photographed
invoices and five contracts, filed under each file's content hash. With them in place the
tests reproduce a full September run with no API key and no network: the same bytes always
give the same reading.

They are test fixtures, not secrets. To refresh them after changing the AI prompt, run
September once with a key (`uv run monthend run September_2026_Lakeshore --refresh`) and copy
the `*.ai-*.json` files from the `readings` folder of the tool's memory (`Month-end close` in
Documents) here.
