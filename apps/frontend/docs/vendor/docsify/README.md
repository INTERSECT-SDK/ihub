# Vendored docsify

`ihub-docs` serves docsify from this directory instead of a CDN so the docs
work in air-gapped clusters. The assets are unmodified copies from the
[`docsify` npm package](https://www.npmjs.com/package/docsify) (MIT, see
`4.13.1/LICENSE`), except that `themes/vue.css` has its Google Fonts
`@import` removed and falls back to system fonts. The versioned directory
also contains `THIRD-PARTY-NOTICES.md` for code bundled by Docsify.

Set `version` to the new release, then update the paths in `../../index.html`.
Unpack the release outside the docs build context so the archive and the
rest of the npm package stay out of the image.

```sh
version='<version>'
upstream_dir="$(mktemp -d)"
(cd "$upstream_dir" && npm pack "docsify@$version" && tar xzf "docsify-$version.tgz")
mkdir -p "$version/themes"
cp "$upstream_dir/package/lib/docsify.min.js" "$upstream_dir/package/LICENSE" "$version/"
python3 -c "import re,sys; sys.stdout.write(re.sub(r'@import url\(\"https://fonts\.googleapis\.com[^;]*;', '', open(sys.argv[1]).read(), count=1))" \
  "$upstream_dir/package/lib/themes/vue.css" > "$version/themes/vue.css"
```

Inventory the code in the new browser bundle using the corresponding release
source, bundle or source map, and lockfile. Include bundled transitive
dependencies and code copied into Docsify's source. Refresh
`<version>/THIRD-PARTY-NOTICES.md` with the full licenses and copyright notices
for that inventory. Record each source with its exact version or commit and
the license path. Keep Docsify's own `LICENSE` beside the notices.

Before publishing, build the docs image from this directory and compare both
files with the copies in the image. Replace `<version>` with the vendored
version.

```sh
docker build -t ihub-docs:notice-check ../.. && (
  for notice in LICENSE THIRD-PARTY-NOTICES.md; do
    docker run --rm --entrypoint cat ihub-docs:notice-check \
      "/usr/share/nginx/html/vendor/docsify/<version>/$notice" |
      cmp "<version>/$notice" - || exit 1
  done
)
```
