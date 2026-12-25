// Record folders that the owner trusts, as Claude's own folder dialog does.
// The launcher asks the owner once per project and keeps the answers on the host.
import fs from 'node:fs';
import path from 'node:path';

const file = path.join(process.env.CLAUDE_CONFIG_DIR, '.claude.json');
let data = {};
try {
  if (!fs.lstatSync(file).isFile()) throw new Error('not a regular file');
  data = JSON.parse(fs.readFileSync(file, 'utf8'));
} catch (error) { if (error.code !== 'ENOENT') throw error; }
const folders = process.argv.slice(2).filter(folder => data.projects?.[folder]?.hasTrustDialogAccepted !== true);
if (folders.length) {
  data.projects ??= {};
  for (const folder of folders) data.projects[folder] = {...data.projects[folder], hasTrustDialogAccepted: true};
  const temporary = `${file}.cx-${process.pid}`;
  try {
    fs.writeFileSync(temporary, JSON.stringify(data, null, 2), {mode: 0o600, flag: 'wx'});
    fs.renameSync(temporary, file);
  } finally { fs.rmSync(temporary, {force: true}); }
}
