# Vendored docsify

`ihub-docs` serves docsify from this directory instead of a CDN so the docs
work in air-gapped clusters. The files are unmodified copies from the
[`docsify` npm package](https://www.npmjs.com/package/docsify) (MIT, see
`4.13.1/LICENSE`), except that `themes/vue.css` has its Google Fonts
`@import` removed; the theme then falls back to system fonts.

To update, replace `<version>` and change the paths in `../../index.html`:

```sh
npm pack docsify@<version>
tar xzf docsify-<version>.tgz
mkdir -p <version>/themes
cp package/lib/docsify.min.js package/LICENSE <version>/
python3 -c "import re,sys; sys.stdout.write(re.sub(r'@import url\(\"https://fonts\.googleapis\.com[^;]*;', '', open('package/lib/themes/vue.css').read(), count=1))" > <version>/themes/vue.css
```
