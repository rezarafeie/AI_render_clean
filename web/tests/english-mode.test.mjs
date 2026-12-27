import test from 'node:test';
import assert from 'node:assert/strict';
import { build } from 'esbuild';
import { createRequire } from 'node:module';
const require = createRequire(new URL('../package.json', import.meta.url));
const load = async contents => {
  const out = await build({ stdin: { contents, resolveDir: new URL('..', import.meta.url).pathname, loader: 'tsx' }, jsx: 'automatic', bundle: true, write: false, format: 'cjs', platform: 'node',
    external: ['react', 'react-dom', 'react/jsx-runtime'], define: { 'import.meta.env': '{}' } });
  const mod = { exports: {} };
  new Function('require', 'module', 'exports', out.outputFiles[0].text)(require, mod, mod.exports);
  return mod.exports;
};

test('English mode: logs, buttons, numbers and lists of facts are shown in English', async () => {
  const { loadEnglish, toEnglish, EN } = await load(`export { loadEnglish, toEnglish } from "./src/i18n/translate"; export { EN } from "./src/i18n/en";`);
  loadEnglish(EN);
  for (const [text, want] of [
    ['دانلود', 'Download'], ['نوشتن فایل', 'Writing a file'], ['در حال فکر کردن…', 'Thinking…'], [' رندر ویدیو ', ' Rendering the video '],
    ['۱۶ مرحله انجام شد · 6m 49s', '16 steps done · 6m 49s'], ['بررسی فایل motion-check.jpg', 'Checking motion-check.jpg'], ['۱۲٫۵ هزار', '12.5K'],
    ['رندر ابری: ۴۰٪ · حدود ۲ دقیقه و ۵ ثانیه باقی مانده', 'Cloud render: 40% · about 2 min 5 s left'],
    ['دارم سوژه را جدا می‌کنم (۲ از ۵) (مرحلهٔ ۳ از ۵)', 'Separating the subject (2 of 5) (step 3 of 5)'],
    ['دارم صحنهٔ ۲، ۳ را کدنویسی می‌کنم.', 'Coding scene 2, 3.'],
    ['یک متن که کسی خودش از دل نوشته', 'یک متن که کسی خودش از دل نوشته'], ['constructor', 'constructor'], ['Version 2', 'Version 2'],
  ]) assert.equal(toEnglish(text), want);
  assert.equal(Object.values(EN).filter(value => /[\u0621-\u064A\u066E-\u06D3۰-۹]/.test(value)).length, 0);
});

test('Chat Markdown: tables, headings, lists after a sentence, code, quotes; never HTML from the text', async () => {
  const { render } = await load(`import { renderToStaticMarkup } from "react-dom/server"; import { RichText } from "./src/studio/RichText"; export const render = (text) => renderToStaticMarkup(<RichText text={text}/>);`);
  const table = render('The plan:\n| Time | On screen |\n|---|:-:|\n| 0–3 s | **Hook** `a|b` |\n| 3–6 s | x \\| y | \nAfter');
  assert.match(table, /<p[^>]*>The plan:<\/p>/); assert.match(table, /<th[^>]*>Time<\/th>/); assert.match(table, /<strong>Hook<\/strong>/);
  assert.match(table, /a\|b<\/code>/); assert.match(table, /x \| y/); assert.match(table, /<p[^>]*>After<\/p>/); assert.equal(table.match(/<tr>/g).length, 3); assert.ok(!table.includes('---'));
  const mixed = render('**What I did**\n- one\n  - inner\n- two\n\n1. a\n2. b\n\n## Title\n> quoted\n---\n```js\n<b>|x|</b>\n```');
  assert.match(mixed, /<p[^>]*><strong>What I did<\/strong><\/p><ul/); assert.match(mixed, /<li>one<ul[^>]*><li>inner<\/li><\/ul><\/li><li>two<\/li>/);
  assert.match(mixed, /<ol[^>]*><li>a<\/li><li>b<\/li><\/ol>/); assert.match(mixed, /<h4[^>]*>Title<\/h4>/); assert.match(mixed, /<blockquote/); assert.match(mixed, /<hr\/>/); assert.match(mixed, /&lt;b&gt;\|x\|/);
  const safe = render('<img src=x onerror=alert(1)> [a](javascript:alert(1)) [site](https://a.co/x) 2 * 3 * 4 snake_case_name');
  assert.ok(!safe.includes('<img')); assert.ok(!/href="javascript/.test(safe)); assert.match(safe, /href="https:\/\/a.co\/x"[^>]*>site<\/a>/); assert.match(safe, /2 \* 3 \* 4 snake_case_name/);
  assert.match(render('first line\nsecond line'), /first line<br\/>second line/);
});
