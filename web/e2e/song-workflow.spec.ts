import {test,expect} from '@playwright/test';
import fs from 'node:fs';

test('song flow shows green completed stages and previews selected image, audio and video',async({page,request})=>{
 const token=process.env.MUSICSTUDIO_API_TOKEN!;const headers={Authorization:`Bearer ${token}`};
 const song=await(await request.post('/api/v1/songs',{headers,data:{title:`Workflow E2E ${Date.now()}`,language:'te'}})).json();
 const imageId=crypto.randomUUID(),audioId=crypto.randomUUID(),videoId=crypto.randomUUID();
 const prefix=`/songs/${song.id}/workflow/assets/`;
 const graph={song,stages:[
 {key:'song',label:'Song',complete:true,artifacts:[{id:song.id,label:song.title,kind:'details',status:'created',data:{title:song.title,language:'Telugu'}}]},
 {key:'images',label:'Images',complete:true,artifacts:[{id:imageId,asset_id:imageId,label:'Romantic anime artwork',kind:'image',status:'generated',media_url:prefix+imageId,data:{mood:'romantic',style:'anime'}}]},
 {key:'audio',label:'Music / MP3',complete:true,artifacts:[{id:audioId,asset_id:audioId,label:'Master v1 · MusicAPI / Suno',kind:'audio',status:'approved',media_url:prefix+audioId,data:{provider:'MusicAPI / Suno'}}]},
 {key:'video',label:'Video / MP4',complete:true,artifacts:[{id:videoId,asset_id:videoId,label:'Full song video · 1080p',kind:'video',status:'ready',media_url:prefix+videoId,data:{duration:3}}]},
 {key:'youtube',label:'YouTube',complete:false,artifacts:[{id:crypto.randomUUID(),label:'YouTube publishing plan',kind:'details',status:'draft',data:{title:'Original song',description:'Awaiting publication'}}]}
 ]};
 await page.route(`**/api/v1/songs/${song.id}/workflow`,route=>route.fulfill({json:graph}));
 await page.route(`**/api/v1/songs/${song.id}/workflow/assets/**`,route=>{
  const id=route.request().url().split('/').pop();
  if(id===imageId)return route.fulfill({contentType:'image/png',body:fs.readFileSync('e2e/fixtures/reference.png')});
  if(id===videoId)return route.fulfill({contentType:'video/mp4',body:fs.readFileSync('e2e/fixtures/camera-a.mp4')});
  const wav=Buffer.alloc(44+16000);wav.write('RIFF',0);wav.writeUInt32LE(wav.length-8,4);wav.write('WAVEfmt ',8);wav.writeUInt32LE(16,16);wav.writeUInt16LE(1,20);wav.writeUInt16LE(1,22);wav.writeUInt32LE(8000,24);wav.writeUInt32LE(16000,28);wav.writeUInt16LE(2,32);wav.writeUInt16LE(16,34);wav.write('data',36);wav.writeUInt32LE(16000,40);return route.fulfill({contentType:'audio/wav',body:wav});
 });
 await page.goto('/');await page.getByLabel('Studio access token').fill(token);await page.getByRole('button',{name:'Open workspace'}).click();await expect(page.getByRole('heading',{name:'Your next great production starts here.'})).toBeVisible();
 await page.goto(`/song-workflow?song=${song.id}`);
 await expect(page.getByRole('button',{name:'Images: completed',exact:true})).toHaveClass(/complete/);
 await expect(page.getByRole('button',{name:'YouTube: incomplete',exact:true})).toHaveClass(/incomplete/);
 await page.getByRole('button',{name:'Images: completed',exact:true}).click();
 await page.getByRole('button',{name:/Romantic anime artwork/}).click();
 await expect(page.getByRole('img',{name:'Romantic anime artwork'})).toBeVisible();
 await page.getByRole('button',{name:'Music / MP3: completed',exact:true}).click();
 await expect(page.locator('audio')).toHaveAttribute('src',/^blob:/);
 await page.getByRole('button',{name:'Video / MP4: completed',exact:true}).click();
 await expect(page.locator('video')).toHaveAttribute('src',/^blob:/);
 await page.getByRole('button',{name:'YouTube: incomplete',exact:true}).click();
 await expect(page.getByText('Awaiting publication',{exact:false})).toBeVisible();
 await page.getByRole('button',{name:'Images: completed',exact:true}).click();
 await expect(page.getByRole('img',{name:'Romantic anime artwork'})).toBeVisible();
 await page.screenshot({path:'test-results/song-workflow.png',fullPage:true});
 await page.setViewportSize({width:390,height:844});expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
});
