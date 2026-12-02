// 4K 生图的浏览器端测试：所有接口都被模拟，不产生真实调用。需要服务已启动（默认 http://127.0.0.1:8710）。
const {chromium} = require("C:/Users/LEAF/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright");
const zlib = require("node:zlib");
const base = process.argv[2] || "http://127.0.0.1:8710";
function png(w, h, rgb) {
  const crcT = Array.from({length: 256}, (_, n) => { let c = n; for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1; return c >>> 0; });
  const crc = b => { let c = 0xffffffff; for (const x of b) c = crcT[(c ^ x) & 255] ^ (c >>> 8); return (c ^ 0xffffffff) >>> 0; };
  const chunk = (t, d) => { const l = Buffer.alloc(4); l.writeUInt32BE(d.length); const td = Buffer.concat([Buffer.from(t), d]); const c = Buffer.alloc(4); c.writeUInt32BE(crc(td)); return Buffer.concat([l, td, c]); };
  const ihdr = Buffer.alloc(13); ihdr.writeUInt32BE(w, 0); ihdr.writeUInt32BE(h, 4); ihdr[8] = 8; ihdr[9] = 2;
  const row = Buffer.concat([Buffer.from([0]), Buffer.from(Array(w).fill(rgb).flat())]);
  return Buffer.concat([Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]), chunk("IHDR", ihdr), chunk("IDAT", zlib.deflateSync(Buffer.concat(Array(h).fill(row)))), chunk("IEND", Buffer.alloc(0))]);
}
const genUrl = "data:image/png;base64," + png(256, 384, [235, 225, 205]).toString("base64");
const field = (form, name) => ((form.match(new RegExp('name="' + name + '"\\r\\n\\r\\n([^\\r]*)')) || [])[1] || "");

let ok = true;
const check = (name, cond) => { ok = ok && !!cond; console.log((cond ? "PASS " : "FAIL ") + name); };

(async () => {
  const browser = await chromium.launch({channel: "chrome", headless: true});
  const page = await browser.newPage({viewport: {width: 1440, height: 1000}});
  const errors = [], gens = [], inpaints = [], configPosts = [];
  let has4k = false;
  page.on("pageerror", e => errors.push(e.message));
  await page.route("**/api/health", r => r.fulfill({json: {ok: true, model: "m", modelReady: true, detail: "ok"}}));
  await page.route("**/api/classify", r => r.fulfill({json: {view: "front"}}));
  await page.route("**/api/analyze", r => r.fulfill({json: {spec: "- gold ring"}}));
  await page.route("**/api/check", r => r.fulfill({json: {match: false, issues: ["花瓣数量多了一片"]}}));
  await page.route("**/api/generate", r => { const f = r.request().postDataBuffer().toString("latin1"); gens.push(f); r.fulfill({json: {image: genUrl, size: "256x384", tier: field(f, "tier"), retries: 0, flags: []}}); });
  await page.route("**/api/inpaint", r => { const f = r.request().postDataBuffer().toString("latin1"); inpaints.push(f); r.fulfill({json: {image: genUrl, mask_used: true, outside_unchanged: true, retries: 0, region: [1, 1, 2, 2]}}); });
  await page.route("**/api/config", async r => {
    if (r.request().method() === "POST") {
      const body = JSON.parse(r.request().postData()); configPosts.push(body);
      if (body.api_key_4k) has4k = true;
      if (body.clear_key_4k) has4k = false;
      return r.fulfill({json: {ok: true, has_key_4k: has4k}});
    }
    return r.fulfill({json: {api_base: "https://x.example/v1", model: "img", vision_model: "vis", has_key: true, has_key_4k: has4k, size_4k: "2560x3840"}});
  });

  await page.goto(base + "/");
  await page.waitForSelector("#tierSeg");

  // 1) 档位选择在生成按钮上方，默认普通生图
  const above = await page.evaluate(() => !!(document.getElementById("tierSeg").compareDocumentPosition(document.getElementById("genAll")) & Node.DOCUMENT_POSITION_FOLLOWING));
  check("tier control is above the generate button", above);
  console.log("options:", (await page.$$eval("#tierSeg button", els => els.map(e => e.textContent.replace(/\s+/g, " ").trim()))).join(" | "));
  check("default is normal", (await page.getAttribute('#tierSeg [data-tier="normal"]', "class")).includes("on"));

  // 2) 设置里有 4K Key 栏，标签名正确、可留空
  await page.click("#reconfigBtn");
  await page.waitForSelector("#cfgDialog[open]");
  const lab = await page.textContent('label[for="cfgKey4k"]');
  check("settings has 'API Key（4K生图模型）' field", lab.includes("API Key（4K生图模型）"));
  check("4K field is optional (not required)", !(await page.$eval("#cfgKey4k", e => e.required)));
  await page.click("#cfgCancel");

  // 3) 上传并用普通生图生成前视图
  await page.setInputFiles("#fileInput", {name: "ring.png", mimeType: "image/png", buffer: png(200, 200, [210, 170, 80])});
  await page.waitForFunction(() => !document.getElementById("genAll").disabled);
  const card = page.locator(".vcard").first();
  await card.locator(".redo").click();
  await page.waitForFunction(() => document.querySelectorAll(".vcard .vers .chip").length >= 1);
  check("normal generate sends tier=normal", gens.length === 1 && field(gens[0], "tier") === "normal");

  // 4) 选 4K 但没有 4K Key：三个生图入口都应弹提示，且不发出任何生图请求
  await page.click('#tierSeg [data-tier="4k"]');
  await card.locator(".redo").click();
  await page.waitForSelector("#tierDialog[open]");
  const msg = await page.textContent("#tierDialog .hint");
  check("prompt tells where to configure (设置 / API Key（4K生图模型）)", msg.includes("设置") && msg.includes("API Key（4K生图模型）"));
  check("single-view generate blocked, no request", gens.length === 1);
  await page.click("#tierBack");
  check("'改回普通生图' switches back", (await page.getAttribute('#tierSeg [data-tier="normal"]', "class")).includes("on"));

  await page.click('#tierSeg [data-tier="4k"]');
  await page.click("#genAll");
  await page.waitForSelector("#tierDialog[open]");
  check("generate-all blocked, no request", gens.length === 1);
  await page.evaluate(() => document.getElementById("tierDialog").close());

  await card.locator(".fix").click();
  await page.waitForSelector("#fixDialog[open]");
  const box = await page.locator("#fixCanvas").boundingBox();
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2); await page.mouse.down();
  for (let i = 0; i < 12; i++) await page.mouse.move(box.x + box.width / 2 + i * 6, box.y + box.height / 2 + i * 3);
  await page.mouse.up();
  await page.click("#fixGo");
  await page.waitForSelector("#tierDialog[open]");
  check("region redo blocked, no request", inpaints.length === 0);
  check("fix dialog stays open with the painted region", await page.$eval("#fixDialog", e => e.open));

  // 5) 去设置填写 4K Key
  await page.click("#tierGo");
  await page.waitForSelector("#cfgDialog[open]");
  await page.fill("#cfgKey4k", "sk-4k-test-not-real");
  await page.click("#cfgSave");
  await page.waitForFunction(() => !document.getElementById("cfgDialog").open);
  const post = configPosts[configPosts.length - 1];
  check("save sends 4K key, main key stays blank (kept server-side)", post.api_key_4k === "sk-4k-test-not-real" && post.api_key === "");

  // 6) 有 Key 后：区域重制和生成都带 tier=4k
  await page.click("#fixGo");
  await page.waitForFunction(() => document.querySelectorAll(".vcard .vers .chip").length >= 2);
  check("region redo sends tier=4k", inpaints.length === 1 && field(inpaints[0], "tier") === "4k");
  await card.locator(".redo").click();
  await page.waitForFunction(() => document.querySelectorAll(".vcard .vers .chip").length >= 3);
  check("generate sends tier=4k", gens.length === 2 && field(gens[1], "tier") === "4k");
  const chips = await card.locator(".vers .chip").evaluateAll(els => els.map(e => (e.classList.contains("k4") ? "4K" : "普通") + (e.classList.contains("local") ? "·局部" : "")));
  console.log("version chips:", chips.join(" "));
  check("version chips mark 4K versions", chips[0] === "普通" && chips[1] === "4K·局部" && chips[2] === "4K");

  check("page errors: none", errors.length === 0);
  if (errors.length) console.log(errors.join(" | "));
  await browser.close();
  console.log(ok ? "ALL PASS" : "SOME FAILED");
  process.exit(ok ? 0 : 1);
})().catch(e => { console.error(e); process.exit(1); });
