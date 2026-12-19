# Codal dividend-related filing types

The collector must not be restricted to the N-13 type code alone.

## Enabled by default

| Codal LetterType ID | Known filing type | Treatment |
|---:|---|---|
| 30 | ن-۱۳ — زمان‌بندی پرداخت سود | Enabled |
| 2225 | زمان‌بندی پرداخت سود سنوات گذشته | Enabled |

These two types are directly described as payment-schedule filings in the available Codal type reference.

## Other filings that may mention dividends

General-meeting decisions and meeting summaries can contain the approved dividend amount per share or the resolution to distribute profit. They are not necessarily payment-timetable notices, so they are not enabled by default to avoid sending material that does not answer when/how shareholders are paid.

They can be added later by setting CODAL_LETTER_TYPES to a comma-separated list after their exact IDs and actual report contents have been verified.

## Design rule

- The code accepts one or more numeric LetterType IDs.
- The configured list is queried one ID at a time.
- Each result is deduplicated by TracingNo.
- The requested LetterType ID is retained with the report so PDF links can be generated with the correct type parameter.
- No additional type is silently enabled merely because its title contains the word "سود".
