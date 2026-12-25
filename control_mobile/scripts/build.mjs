import { build } from 'esbuild';
import { mkdir, copyFile, rm } from 'node:fs/promises';
await rm('dist', {recursive:true,force:true});
await mkdir('dist', {recursive:true});
for(const name of ['index.html','style.css','icon.svg']) await copyFile('src/'+name,'dist/'+name);
await build({entryPoints:['src/app.js'], bundle:true,minify:true,format:'esm',target:['chrome85','safari15'],outfile:'dist/app.js',legalComments:'inline'});
