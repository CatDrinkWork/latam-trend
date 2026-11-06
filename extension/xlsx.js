// xlsx.js —— 零依赖生成真正的 .xlsx（OOXML：zip 用 STORE 不压缩 + CRC32，单元格用内联字符串）。
// 供 popup「导出选中·Excel」使用，和 CSV 一样纯前端下载，不依赖本地看板。
(function (global) {
  const enc = new TextEncoder();

  function crcTable() {
    const t = new Int32Array(256);
    for (let n = 0; n < 256; n++) {
      let c = n;
      for (let k = 0; k < 8; k++) c = c & 1 ? 0xEDB88320 ^ (c >>> 1) : c >>> 1;
      t[n] = c;
    }
    return t;
  }
  const CRC_T = crcTable();
  function crc32(u8) {
    let c = 0 ^ -1;
    for (let i = 0; i < u8.length; i++) c = CRC_T[(c ^ u8[i]) & 0xFF] ^ (c >>> 8);
    return (c ^ -1) >>> 0;
  }
  const le = (n) => [n & 255, (n >>> 8) & 255, (n >>> 16) & 255, (n >>> 24) & 255];
  const le2 = (n) => [n & 255, (n >>> 8) & 255];

  function zipStore(files) {
    const parts = [];
    const central = [];
    let offset = 0;
    for (const f of files) {
      const name = enc.encode(f.name);
      const data = f.data;
      const crc = crc32(data);
      const localStart = offset;
      const lh = new Uint8Array([].concat(
        le(0x04034b50), le2(20), le2(0x0800), le2(0), le2(0), le2(0),
        le(crc), le(data.length), le(data.length), le2(name.length), le2(0)
      ));
      parts.push(lh, name, data);
      offset += lh.length + name.length + data.length;
      const cd = new Uint8Array([].concat(
        le(0x02014b50), le2(20), le2(20), le2(0x0800), le2(0), le2(0), le2(0),
        le(crc), le(data.length), le(data.length), le2(name.length), le2(0), le2(0),
        le2(0), le2(0), le(0), le(localStart)
      ));
      central.push({ cd, name });
    }
    let cdSize = 0;
    for (const c of central) cdSize += c.cd.length + c.name.length;
    const cdOffset = offset;
    for (const c of central) { parts.push(c.cd, c.name); offset += c.cd.length + c.name.length; }
    const eocd = new Uint8Array([].concat(
      le(0x06054b50), le2(0), le2(0), le2(central.length), le2(central.length),
      le(cdSize), le(cdOffset), le2(0)
    ));
    parts.push(eocd);
    const total = parts.reduce((a, p) => a + p.length, 0);
    const out = new Uint8Array(total);
    let o = 0;
    for (const p of parts) { out.set(p, o); o += p.length; }
    return out;
  }

  function colLetter(i) {
    let s = "";
    i += 1;
    while (i > 0) { const m = (i - 1) % 26; s = String.fromCharCode(65 + m) + s; i = Math.floor((i - 1) / 26); }
    return s;
  }
  function xmlEscape(v) {
    return String(v)
      .replace(/[\u0000-\u0008\u000B\u000C\u000E-\u001F]/g, "")
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  }
  function cellXml(ref, val) {
    if (val == null || val === "") return `<c r="${ref}"/>`;
    if (typeof val === "number" && isFinite(val)) return `<c r="${ref}"><v>${val}</v></c>`;
    const s = xmlEscape(val);
    return `<c r="${ref}" t="inlineStr"><is><t xml:space="preserve">${s}</t></is></c>`;
  }

  function makeWorkbook(sheetXml, sheetName) {
    const name = xmlEscape(sheetName || "Sheet1");
    const files = [
      { name: "[Content_Types].xml", data: enc.encode(`<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>`) },
      { name: "_rels/.rels", data: enc.encode(`<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>`) },
      { name: "xl/workbook.xml", data: enc.encode(`<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="${name}" sheetId="1" r:id="rId1"/></sheets></workbook>`) },
      { name: "xl/_rels/workbook.xml.rels", data: enc.encode(`<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/></Relationships>`) },
      { name: "xl/worksheets/sheet1.xml", data: enc.encode(sheetXml) },
    ];
    return new Blob([zipStore(files)], { type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" });
  }

  const WS_OPEN = `<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>`;

  function buildXlsx(rows, columns, sheetName) {
    const head = (columns || []).map((c, i) => cellXml(colLetter(i) + "1", c)).join("");
    let xml = WS_OPEN + `<row r="1">${head}</row>`;
    (rows || []).forEach((row, ri) => {
      const r = ri + 2;
      const cells = columns.map((c, ci) => cellXml(colLetter(ci) + r, row[c])).join("");
      xml += `<row r="${r}">${cells}</row>`;
    });
    xml += `</sheetData></worksheet>`;
    return makeWorkbook(xml, sheetName || "TK选品");
  }

  // 矩阵写法：matrix 是“行数组的数组”，每个元素是单元格值（字符串/数字/空）；行号按顺序从 1 起。
  // 供导出官方「批量上传」模板使用（第 1~4 行固定表头 + 第 7 行起数据，可传空行占位 5/6 行）。
  function buildXlsxMatrix(matrix, sheetName) {
    let xml = WS_OPEN;
    (matrix || []).forEach((rowArr, ri) => {
      const r = ri + 1;
      const cells = (rowArr || []).map((v, ci) => cellXml(colLetter(ci) + r, v)).join("");
      xml += `<row r="${r}">${cells}</row>`;
    });
    xml += `</sheetData></worksheet>`;
    return makeWorkbook(xml, sheetName || "Template");
  }

  global.buildXlsx = buildXlsx;
  global.buildXlsxMatrix = buildXlsxMatrix;
})(self);
