import fs from 'node:fs';
import path from 'node:path';

const DOCS_DIR = path.resolve('docs');
const checkMode = process.argv.includes('--check');

function discoverDocs(dir) {
  if (!fs.existsSync(dir)) return [];
  const entries = fs.readdirSync(dir, { withFileTypes: true });
  const docs = [];
  for (const entry of entries) {
    if (!entry.isFile() || !entry.name.endsWith('.md')) continue;
    const absPath = path.join(dir, entry.name);
    const content = fs.readFileSync(absPath, 'utf8');
    if (/^##\s+快速定位目录\s*$/m.test(content)) {
      docs.push(path.posix.join('docs', entry.name));
    }
  }
  return docs.sort();
}

function parseHeadings(lines) {
  const headings = [];
  let inCodeFence = false;
  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i];
    if (/^```/.test(line.trimStart())) {
      inCodeFence = !inCodeFence;
      continue;
    }
    if (inCodeFence) continue;
    const match = line.match(/^(#{2,3})\s+(.+?)\s*$/);
    if (!match) continue;
    headings.push({
      level: match[1].length,
      title: match[2].trim(),
      startLine: i + 1,
    });
  }
  for (let i = 0; i < headings.length; i += 1) {
    let endLine = lines.length;
    for (let j = i + 1; j < headings.length; j += 1) {
      if (headings[j].level <= headings[i].level) {
        endLine = headings[j].startLine - 1;
        break;
      }
    }
    headings[i].endLine = endLine;
  }
  return headings;
}

function syncFile(relPath) {
  const absPath = path.resolve(relPath);
  const raw = fs.readFileSync(absPath, 'utf8');
  const eol = raw.includes('\r\n') ? '\r\n' : '\n';
  const lines = raw.split(/\r?\n/);

  const tocHeadingIdx = lines.findIndex((line) => /^##\s+快速定位目录\s*$/.test(line));
  if (tocHeadingIdx === -1) {
    throw new Error(`${relPath}: missing "## 快速定位目录"`);
  }

  let tocEndIdx = lines.length;
  for (let i = tocHeadingIdx + 1; i < lines.length; i += 1) {
    if (/^##\s+/.test(lines[i])) {
      tocEndIdx = i;
      break;
    }
  }

  const headings = parseHeadings(lines);
  const headingByTitle = new Map();
  for (const h of headings) {
    if (h.title === '快速定位目录') continue;
    if (!headingByTitle.has(h.title)) {
      headingByTitle.set(h.title, h);
    }
  }

  const mismatches = [];
  const nextLines = [...lines];

  for (let i = tocHeadingIdx + 1; i < tocEndIdx; i += 1) {
    const line = lines[i];
    const match = line.match(/^(\s*-\s+)(.+?)：(L\d+–(?:L\d+|末尾))(.*)$/);
    if (!match) continue;

    const [, prefix, title, currentRange, suffix] = match;
    const heading = headingByTitle.get(title.trim());
    if (!heading) {
      throw new Error(`${relPath}:${i + 1}: TOC heading "${title}" not found in document`);
    }

    const expectedRange = currentRange.endsWith('末尾')
      ? `L${heading.startLine}–末尾`
      : `L${heading.startLine}–L${heading.endLine}`;

    if (currentRange !== expectedRange) {
      mismatches.push({
        line: i + 1,
        title,
        actual: currentRange,
        expected: expectedRange,
      });
      nextLines[i] = `${prefix}${title}：${expectedRange}${suffix}`;
    }
  }

  const nextRaw = nextLines.join(eol);
  return { mismatches, changed: nextRaw !== raw, nextRaw };
}

const docs = discoverDocs(DOCS_DIR);
if (docs.length === 0) {
  console.log('No docs with "## 快速定位目录" found under docs/.');
  process.exit(0);
}

let hasMismatch = false;
for (const doc of docs) {
  const { mismatches, changed, nextRaw } = syncFile(doc);
  if (checkMode) {
    if (mismatches.length > 0) {
      hasMismatch = true;
      console.error(`TOC out of sync in ${doc}:`);
      for (const m of mismatches) {
        console.error(`  line ${m.line} (${m.title}): ${m.actual} -> ${m.expected}`);
      }
    }
  } else if (changed) {
    fs.writeFileSync(path.resolve(doc), nextRaw, 'utf8');
    console.log(`Updated TOC in ${doc} (${mismatches.length} entries).`);
  } else {
    console.log(`OK: ${doc}`);
  }
}

if (checkMode) {
  if (hasMismatch) {
    console.error('Run `node scripts/sync-doc-toc.mjs` to update TOC line numbers.');
    process.exit(1);
  }
  console.log('All doc TOC line numbers are in sync.');
}
