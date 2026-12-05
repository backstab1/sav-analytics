# Third-party notices / Сторонние компоненты

This file records third-party notices. It is not a license grant for SAV
Analytics or a statement about ownership of its application code.

## Bundled fonts

The WOFF2 assets are redistributed under the SIL Open Font License 1.1.
Their embedded notices and font-family names are preserved. The respective
license texts are included next to the fonts:

| Family | Embedded version | Embedded copyright | License text |
| --- | --- | --- | --- |
| Inter | 4.001 | Copyright 2016 The Inter Project Authors | [Inter](src/sav_analytics/static/fonts/OFL.txt) |
| Inter Tight | 3.004 | Copyright 2022 The Inter Project Authors | [Inter Tight](src/sav_analytics/static/fonts/licenses/intertight.txt) |
| JetBrains Mono | 2.211 | Copyright 2020 The JetBrains Mono Project Authors | [JetBrains Mono](src/sav_analytics/static/fonts/licenses/jetbrainsmono.txt) |
| Unbounded | 1.701 | Copyright 2022 The Unbounded Project Authors | [Unbounded](src/sav_analytics/static/fonts/licenses/unbounded.txt) |

Upstream notices: [Inter](https://github.com/rsms/inter),
[Inter Tight](https://github.com/rsms/inter-tight),
[JetBrains Mono](https://github.com/JetBrains/JetBrainsMono),
[Unbounded](https://github.com/googlefonts/unbounded). Inter's notice as
embedded in the redistributed files is retained verbatim; the current
upstream notice can apply to a different revision.

## Dependencies and system components

Python runtime dependency pins are recorded in `uv.lock`. The built
environment also includes a Python base image and its OS packages and,
depending on deployment, separate PostgreSQL, Caddy and backup images.
The application image uses Debian's libpq and OpenSSL for its PostgreSQL
client. The development lock also lists the optional psycopg-binary wheel,
whose embedded libraries have their own notices.
Generate and review a separate component and license inventory for every
distributed platform/image; the lockfile alone is not that inventory.
Keep the applicable notices and source-offer requirements, if any, with
the actual distribution. Do not list external assets or third-party
libraries as independently authored SAV Analytics source.
