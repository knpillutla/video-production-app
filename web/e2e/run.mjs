// Reproduce the public localhost origin inside the browser-test container.
// Real browser Origin/CSRF behavior is preserved; no security headers are overridden.
import http from 'node:http';
import {spawn} from 'node:child_process';
const origin=new URL(process.env.BASE_URL||'http://localhost:13000');
if(origin.hostname!=='localhost'||origin.protocol!=='http:'||origin.port!=='13000') throw new Error('Browser runner is for a localhost HTTP acceptance environment only');
const proxy=http.createServer((req,res)=>{
 const upstream=http.request({hostname:'web-e2e',port:8080,path:req.url,method:req.method,headers:req.headers},response=>{res.writeHead(response.statusCode,response.headers);response.pipe(res);});
 upstream.on('error',()=>{res.writeHead(502);res.end('Studio upstream unavailable');});
 req.pipe(upstream);
});
proxy.listen(Number(origin.port||80),'127.0.0.1',()=>{
 const child=spawn('npm',['run','test:e2e','--',...process.argv.slice(2)],{stdio:'inherit',env:process.env});
 child.on('exit',code=>{proxy.close();process.exit(code??1);});
});


