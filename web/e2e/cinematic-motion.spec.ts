import {test,expect} from '@playwright/test';
import {readFileSync} from 'node:fs';

test('cinematic locations, cast arrangements and separate storyboard/motion approval',async({page,request})=>{
 const token=process.env.MUSICSTUDIO_API_TOKEN!;const headers={Authorization:`Bearer ${token}`};
 const song=await(await request.post('/api/v1/songs',{headers,data:{title:`Cinematic E2E ${Date.now()}`,language:'te',music_brief:'Romantic Telugu song in a Swiss Alps valley'}})).json();
 const id=crypto.randomUUID(),version=crypto.randomUUID();let options:any;let records:any[]=[];let motionCalls=0;
 const timeline=Array.from({length:24},(_,i)=>({position:i,start_seconds:i*5,duration_seconds:5,generation_seconds:5,location:{background:'Swiss Alps valley',country:'Switzerland',region:'Swiss Alps',city:'Lauterbrunnen'},camera:'Slow cinematic dolly',motion_prompt:'Gentle natural motion, stable identity and wardrobe'}));
 await page.route(`**/api/v1/songs/${song.id}/versions`,route=>route.fulfill({json:[{id:version,version:1,status:'approved',role:'master'}]}));
 await page.route(`**/api/v1/songs/${song.id}/videos**`,async route=>{
  if(route.request().method()==='POST'){
   options=route.request().postDataJSON();records=[{id,title:song.title,status:'proposed',estimate_microusd:240000,provider:{platform:'fal',model:'fal-ai/z-image/turbo'},images:[],clips:[],motion:{},video_asset_id:null,payload:{options:{...options,image_count:24},timeline,duration_seconds:120,seconds_per_image:5,unit_estimate_microusd:10000,cost_note:'Storyboard only; motion approval is separate',prompts:timeline.map(s=>s.motion_prompt)}}];
   await route.fulfill({status:201,json:records[0]});
  }else await route.fulfill({json:records});
 });
 await page.route(`**/api/v1/song-videos/${id}/**`,async route=>{
  const path=new URL(route.request().url()).pathname;
  if(path.endsWith('/media'))return route.fulfill({contentType:'image/png',body:readFileSync(new URL('./fixtures/reference.png',import.meta.url))});
  if(path.endsWith('/approve')){records[0].status='storyboard_review';records[0].images=timeline.map(s=>({position:s.position,asset_id:crypto.randomUUID()}));}
  if(path.endsWith('/motion-plan')){const body=route.request().postDataJSON();records[0].motion={provider:{platform:'fal',model:'fal-ai/kling-video/o3/standard/reference-to-video'},prompts:body.prompts,base_microusd:12000000,reserve_microusd:14400000,generated_seconds:120,replacement_allowance_percent:20,approved:false,note:'Test budget estimate'};}
  if(path.endsWith('/motion-approve')){motionCalls++;records[0].motion.approved=true;records[0].status='generating';}
  await route.fulfill({json:records[0]});
 });
 await page.goto('/');await page.getByLabel('Studio access token').fill(token);await page.getByRole('button',{name:'Open workspace'}).click();
 await page.goto(`/songs/${song.id}`);
 await page.getByLabel('Video format',{exact:true}).selectOption('motion_cinematic');
 await expect(page.getByLabel('Generated shot length',{exact:false})).toHaveValue('5');
 await page.getByLabel('Background',{exact:true}).fill('Swiss Alps valley');
 await page.getByLabel('Country',{exact:true}).fill('Switzerland');
 await page.getByRole('textbox',{name:'City',exact:true}).fill('Lauterbrunnen');
 await page.getByLabel('On-screen cast arrangement',{exact:true}).selectOption('female_solo');
 await expect(page.getByLabel('Female artist library',{exact:true})).toBeVisible();
 await expect(page.getByLabel('Male artist library',{exact:true})).toHaveCount(0);
 await page.getByLabel('On-screen cast arrangement',{exact:true}).selectOption('duet');
 await expect(page.getByLabel('Male artist library',{exact:true})).toBeVisible();
 await page.getByLabel('On-screen cast arrangement',{exact:true}).selectOption('scenery');
 await page.getByRole('button',{name:'Plan song video & image cost'}).click();
 await expect.poll(()=>options?.video_type).toBe('motion_cinematic');expect(options.shot_seconds).toBe(5);expect(options.scene_locations[0].country).toBe('Switzerland');
 await expect(page.getByRole('button',{name:'Approve motion cost & generate clips'})).toHaveCount(0);
 const imageApproval=page.locator('form').filter({has:page.getByRole('button',{name:'Approve images & create song video'})});
 for(const box of await imageApproval.getByRole('checkbox').all())await box.check();
 await imageApproval.getByRole('button').click();
 await expect(page.getByRole('img',{name:'Storyboard shot 1',exact:true})).toBeVisible();
 await expect(page.getByLabel('Storyboard shot',{exact:true}).locator('option')).toHaveCount(24);
 await page.getByRole('button',{name:'Quote reviewed motion shots'}).click();
 await expect(page.getByText('Motion reserve including allowance:',{exact:false})).toContainText('$14.40');
 await page.getByRole('textbox',{name:'Motion direction for selected shot',exact:true}).fill('A revised gentle dolly preserving the reviewed cast');
 await expect(page.getByRole('button',{name:'Approve motion cost & generate clips'})).toBeDisabled();
 await page.getByRole('button',{name:'Quote reviewed motion shots'}).click();
 await expect(page.getByRole('button',{name:'Approve motion cost & generate clips'})).toBeEnabled();
 await page.screenshot({path:'test-results/cinematic-storyboard-review.png',fullPage:true});
 const approval=page.locator('form').filter({has:page.getByRole('button',{name:'Approve motion cost & generate clips'})});
 for(const box of await approval.getByRole('checkbox').all())await box.check();
 await approval.getByRole('button').click();await expect.poll(()=>motionCalls).toBe(1);
 await page.setViewportSize({width:390,height:844});expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
});

