import { build } from 'esbuild';
import { mkdir, copyFile, rm, readFile } from 'node:fs/promises';
const version=JSON.parse(await readFile('release-version.json','utf8'));
const pkg=JSON.parse(await readFile('package.json','utf8'));
if(!Number.isInteger(version.version_code)||version.version_code<1||version.version_code>2100000000||version.version_name!==pkg.version)throw Error('release version mismatch');
await rm('dist', {recursive:true,force:true});
await mkdir('dist', {recursive:true});
for(const name of ['index.html','style.css','icon.svg']) await copyFile('src/'+name,'dist/'+name);
await build({entryPoints:['src/app.js'], bundle:true,minify:true,format:'esm',target:['chrome85','safari15'],outfile:'dist/app.js',legalComments:'inline'});
