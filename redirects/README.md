# Redirects from the retired documentation sites

`py.idfkit.com` and `js.idfkit.com` are retired. Both stop publishing and both redirect
permanently to `developers.idfkit.com`, and no address either site published may break
(FR-056, SC-020). This directory holds the one map that says where each address goes, and this
page holds the format, the cutover procedure, and the revert.

| File | What it is |
| ---- | ---------- |
| `path-map.json` | The map. One file, both hosts. |
| `../old-sitemaps/` | The address inventory captured while both sites still published (FR-086). |
| `../scripts/build_redirect_site.py` | Builds a host's redirect pages from the map. |
| `../scripts/check_redirects.py` | Checks the published result against the inventory. |

## The format

`path-map.json`, UTF-8, JSON with no schema dependency, readable by `json.load` in Python and
`JSON.parse` in Node without installing anything.

```json
{
  "map_version": 1,
  "unified_site": "https://developers.idfkit.com",
  "retired_hosts": {
    "py.idfkit.com": {
      "fallback": "/",
      "prefix_fallbacks": { "/api/": "/reference/" },
      "routes": { "/api/document/": "/api/document/" }
    }
  },
  "notes": [
    { "host": "py.idfkit.com", "path": "/idfkit-dev-guide/", "note": "why this one moved" }
  ]
}
```

- **`map_version`** is an integer. A reader that does not know the version stops rather than
  guessing. It is `1`.
- **`unified_site`** is the origin every target is resolved against, with no trailing slash.
- **`retired_hosts`** is keyed by bare hostname, no scheme.
- **`routes`** is the exact table: one entry for every address the host published, taken from
  the captured sitemap. Keys and values are absolute paths beginning with `/`, and directory
  paths end with `/`, which is how MkDocs publishes them.
- **`prefix_fallbacks`** catches addresses that are not in `routes`. Keys are path prefixes,
  values are the section landing page they fall back to.
- **`fallback`** catches what no prefix catches. It is `/`.
- **`notes`** is a flat list of records, each naming a host, a path, and prose. Notes carry
  caveats, not routing: nothing resolves through them. A note may name a path that is not a
  published address, to record a dependency.

### Resolution

Given an incoming path on a retired host, in order:

1. an exact match in `routes`;
2. otherwise the **longest** matching prefix in `prefix_fallbacks`;
3. otherwise `fallback`.

The result is always a path, so the answer is never a 404 (FR-056). The target is
`unified_site` + that path.

`build_redirect_site.py` implements steps 1 to 3 in Python for the pages it writes ahead of
time, and emits the same table into `404.html`, where the browser applies the same three steps
to whatever address it was actually given. The two implementations were checked against each
other on the same inputs.

### What the build writes

For each host: one `index.html` per entry in `routes`, carrying a `<link rel="canonical">` and
a `<meta http-equiv="refresh">` at the new address plus a visible sentence with the link; a
`404.html` carrying the table; a `CNAME`; and a `REDIRECTS_ONLY` sentinel file that
`archive-retired-site.yml` uses to refuse to archive a redirect build by mistake.

The build verifies itself: it fails if any address in `../old-sitemaps/<host>.sitemap.xml` has
no entry in `routes`.

```bash
uv run python scripts/build_redirect_site.py --host py.idfkit.com --out site
uv run python scripts/build_redirect_site.py --host js.idfkit.com --out site
```

## What moved, and what did not

`py.idfkit.com` mostly survives the merge unchanged: 88 of its 89 addresses keep their path on
the unified site. The exception is `/idfkit-dev-guide/`, which has no same-path successor; the
map routes it to `/explanation/developing-with-an-ai-assistant/` and says why. The 17
`/agent-references/` addresses keep no same-path page either: the unified site retired those
topic pages, and they land on that same explanation page.

`js.idfkit.com` is the side that moves, since its pages fold into the Python repository's docs
tree. Five of its addresses are the generated TypeScript API reference, which the unified site
does not carry yet; they land on the reference section landing page and are marked
`PROVISIONAL` in `notes` until the phase that pins a TypeDoc artefact repoints them.

## The cutover

Both hosts are served by one CloudFront distribution, the `retire-hosts` stack in
`redirects/cloudfront/`, whose function answers every request with a **301** resolved through
this map. Not GitHub Pages: a retired host must answer a permanent redirect (`check_surfaces.py`
in `idfkit-developers` fails any 2xx), and Pages can only serve the meta-refresh pages
`build_redirect_site.py` writes, with a 200. Those pages and `deploy-py-redirects.yml` stay as
the fallback, switched `off`.

`scripts/build_redirect_function.py` generates `cloudfront/retire-hosts.yaml` from the map, and
`tests/test_build_redirect_function.py` fails when it is stale and runs the function under Node
against every captured address. **After editing the map, rerun the generator and redeploy.**

1. **Archive both last full builds.** Run `archive-retired-site` in `idfkit` and in
   `idfkit-js`, leaving the defaults. Nothing in this cutover rewrites either `gh-pages`
   branch, so this is insurance rather than the only copy, but it costs nothing.
2. **Pin the hosts to GitHub Pages' addresses.** `cloudfront/swap-dns.sh <zone id> --pin-pages`,
   then again with `--apply`. While a host is a CNAME to `idfkit.github.io`, a CA checking CAA
   follows the CNAME and finds GitHub's records, which do not allow Amazon, so ACM's
   validation fails outright. Pages serves the same sites on its A and AAAA addresses, so
   nothing changes for readers, and CAA falls back to `idfkit.com`'s records, which allow
   Amazon.
3. **Deploy the stack** in `us-east-1`, as a principal holding `cloudfront/iam-policy.json`.
   It creates the certificate, the function and the distribution, and touches no DNS:

   ```bash
   aws cloudformation deploy --region us-east-1 --stack-name retire-hosts \
     --template-file redirects/cloudfront/retire-hosts.yaml \
     --parameter-overrides HostedZoneId=<idfkit.com zone id>
   ```

4. **Swap DNS.** `cloudfront/swap-dns.sh <zone id>` prints the change; add `--apply` to make
   it. Each host's records are replaced by A and AAAA aliases to the distribution in one atomic
   batch.
5. **Check.** `scripts/check_redirects.py --live`, and the `surfaces` workflow in
   `idfkit-developers`, which must show both hosts green.
6. **Remove the custom domains from GitHub Pages** in `idfkit` and `idfkit-js`, once step 5
   passes and not before. Until DNS has moved, removing them makes the hosts serve GitHub 404s.

## Reversibility

### What is retained

The CloudFront cutover changes DNS and nothing else. Both `gh-pages` branches keep the last full
builds, and `idfkit-js/docs/`, `idfkit-js/mkdocs.yml` and `idfkit-js/CNAME` are untouched. The
archived artefacts are a second copy:

| Artefact | Repository | Retention |
| -------- | ---------- | --------- |
| `py.idfkit.com-last-full-build` | `idfkit` | **90 days** |
| `js.idfkit.com-last-full-build` | `idfkit-js` | **90 days** |

90 days is GitHub's maximum for a public repository. Each artefact carries an
`ARCHIVE-MANIFEST.txt` naming the host, the commit, the date, and the window.

### Reverting

```bash
redirects/cloudfront/swap-dns.sh <zone id> --revert           # show
redirects/cloudfront/swap-dns.sh <zone id> --revert --apply   # restore the CNAMEs
```

That points both hosts back at `idfkit.github.io` (`--pin-pages --apply` points them at its
addresses instead, which serves the same sites). If step 5 has run, add each custom domain
back in its repository's Pages settings first, or the old sites answer GitHub 404s. The stack can
stay deployed; it costs nothing without traffic.

### What becomes irreversible, and when

Only a deploy that rewrites a `gh-pages` branch. Both use `force_orphan`, so the first one
leaves the old build in neither the branch nor its history, and from then on the archived
artefact is the only copy until it expires. `deploy-py-redirects.yml` and
`deploy-js-redirects.yml` are such deploys, which is one more reason they stay `off`, and they
still refuse to run without an unexpired artefact.

## Open items

- The five generated TypeScript API reference addresses are provisional, marked in `notes`.
  Repoint them when the TypeDoc artefact is pinned onto the unified site.
