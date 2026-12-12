// Builds the widget into one self-contained HTML file (MCP Apps hosts load a
// single document): the bundled script and styles inlined in src/index.html.
// Output: dist/map.html, and a copy where the Python server reads it in dev.
import { build } from 'esbuild'
import { mkdir, readFile, writeFile } from 'node:fs/promises'

const common = { bundle: true, minify: true, write: false, logLevel: 'warning' }
const [js, css] = await Promise.all([
  build({ ...common, entryPoints: ['src/main.ts'], format: 'iife', target: 'es2020' }),
  build({ ...common, entryPoints: ['src/style.css'], loader: { '.png': 'dataurl', '.svg': 'dataurl' } }),
])
const template = await readFile('src/index.html', 'utf8')
// Function replacers: minified code contains `$&`-style sequences.
const html = template
  .replace('/*__CSS__*/', () => css.outputFiles[0].text)
  .replace('/*__JS__*/', () => js.outputFiles[0].text.replaceAll('</script', '<\\/script'))

const targets = [process.env.WIDGET_OUT ?? 'dist/map.html']
if (!process.env.WIDGET_OUT) targets.push('../src/adiresy_mcp/static/map.html')
for (const out of targets) {
  await mkdir(out.slice(0, out.lastIndexOf('/')), { recursive: true })
  await writeFile(out, html)
}
console.log(`map.html: ${(html.length / 1024).toFixed(0)} KiB -> ${targets.join(', ')}`)
