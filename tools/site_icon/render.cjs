// 网站图标「线装书」：蓝封面、白题签、红印、四眼线。一共五处，改图标时一起改：
//
//   web/templates/_logo.html           侧栏、手机顶栏，24 到 36 像素：线细，题签空着
//   web/templates/_logo_title.html     问库和文章页问答的欢迎语、404，48 像素起：题签上写站名，字是轮廓，不靠系统字体
//   web/static/favicon.svg             浏览器标签页，16 像素：线粗一倍、都落在偶数格上，普通屏也不糊；深色系统换亮一档的封面
//   web/static/favicon.ico             不认 SVG 站标的浏览器（Safari 26 以前）：favicon.svg 浅色那一版的 16、32 像素
//   web/static/apple-touch-icon.png    手机桌面、Mac 程序坞：同目录 apple-touch-icon.svg 的 180 像素，铺满、不透明，圆角由系统切
//
// 前三个直接改文件。后两个是位图，改完 SVG 跑一次重画：
//   node tools/site_icon/render.cjs        要 playwright-core；自带的浏览器找不到时设 ICON_CHROMIUM=<Chromium 路径>
const fs = require('node:fs');
const path = require('node:path');
const {chromium} = require('playwright-core');

const STATIC = path.join(__dirname, '../../src/researchlib/web/static');

async function png(browser, file, size, transparent) {
  const page = await browser.newPage({viewport: {width: size, height: size}, colorScheme: 'light'});
  await page.setContent('<style>body{margin:0}svg{display:block;width:100vw;height:100vh}</style>' + fs.readFileSync(file, 'utf8'));
  const image = await page.screenshot({omitBackground: transparent});
  await page.close();
  return image;
}

// ICO：6 字节文件头，每张图 16 字节目录，后面接 PNG 原样。
function ico(images) {
  const head = Buffer.alloc(6 + 16 * images.length);
  head.writeUInt16LE(1, 2);
  head.writeUInt16LE(images.length, 4);
  let offset = head.length;
  images.forEach(({size, data}, i) => {
    const at = 6 + 16 * i;
    head.writeUInt8(size, at);
    head.writeUInt8(size, at + 1);
    head.writeUInt16LE(1, at + 4);
    head.writeUInt16LE(32, at + 6);
    head.writeUInt32LE(data.length, at + 8);
    head.writeUInt32LE(offset, at + 12);
    offset += data.length;
  });
  return Buffer.concat([head, ...images.map(({data}) => data)]);
}

(async () => {
  const browser = await chromium.launch({executablePath: process.env.ICON_CHROMIUM || undefined});
  const touch = await png(browser, path.join(__dirname, 'apple-touch-icon.svg'), 180, false);
  const tab = [];
  for (const size of [16, 32]) tab.push({size, data: await png(browser, path.join(STATIC, 'favicon.svg'), size, true)});
  await browser.close();
  fs.writeFileSync(path.join(STATIC, 'apple-touch-icon.png'), touch);
  fs.writeFileSync(path.join(STATIC, 'favicon.ico'), ico(tab));
})();
