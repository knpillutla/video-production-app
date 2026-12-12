import { gzipSync } from 'node:zlib';
import { readFileSync,readdirSync } from 'node:fs';
const files=readdirSync('/app/dist/assets');
const sizes=files.filter(f=>/\.(js|css)$/.test(f)).map(file=>({file,gzipBytes:gzipSync(readFileSync('/app/dist/assets/'+file)).length}));
for(const item of sizes){const budget=item.file.endsWith('.css')?25*1024:item.file.startsWith('index-')?200*1024:100*1024;if(item.gzipBytes>budget)throw new Error(`${item.file} exceeds gzip budget ${budget}`);}
console.log(JSON.stringify({status:'passed',assets:sizes},null,2));
