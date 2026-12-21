// Preserve the supplied license texts of bundled runtime dependencies. No additional build tool.
import { execFileSync } from 'node:child_process';
import { readFile, readdir, writeFile } from 'node:fs/promises';
import path from 'node:path';

if (!process.env.npm_execpath) throw new Error('Run this script through npm run build.');
const directories = execFileSync(process.execPath,
  [process.env.npm_execpath, 'ls', '--omit=dev', '--parseable', '--all'], { encoding: 'utf8' })
  .trim().split(/\r?\n/).filter(directory => path.resolve(directory) !== process.cwd());
const notices = ['Arogo frontend — third-party runtime notices\n\nOriginal Arogo artwork and source: Apache-2.0.\n'];
for (const directory of [...new Set(directories)].sort()) {
  const metadata = JSON.parse(await readFile(path.join(directory, 'package.json'), 'utf8'));
  const licenses = (await readdir(directory)).filter(name => /^licen[cs]e(?:\..*)?$/i.test(name)).sort();
  if (!licenses.length) throw new Error(`Missing runtime license text: ${metadata.name}`);
  notices.push(`\n${'='.repeat(60)}\n${metadata.name} ${metadata.version}\n`);
  for (const license of licenses) notices.push(await readFile(path.join(directory, license), 'utf8'));
}
await writeFile('../src/arogo/web/assets/third-party-notices.txt', notices.join('\n'), 'utf8');
