import {test,expect} from '@playwright/test';

test('song video defaults to one image and saves style/count choices before paid approval',async({page,request})=>{
 const token=process.env.MUSICSTUDIO_API_TOKEN!;const headers={Authorization:`Bearer ${token}`};
 const song=await(await request.post('/api/v1/songs',{headers,data:{title:`Song Video E2E ${Date.now()}`,language:'fr',music_brief:'Tender romantic melody'}})).json();
 const version=crypto.randomUUID();let options:Record<string,unknown>|null=null;
 await page.route(`**/api/v1/songs/${song.id}/versions`,route=>route.fulfill({json:[{id:version,version:1,status:'approved',role:'master'}]}));
 let records:unknown[]=[];
 await page.route(`**/api/v1/songs/${song.id}/videos**`,async route=>{
  if(route.request().method()==='POST'){
   options=route.request().postDataJSON();
   records=[{id:crypto.randomUUID(),title:song.title,status:'proposed',estimate_microusd:30000,provider:{platform:'fal',model:'fal-ai/z-image/turbo'},images:[],video_asset_id:null,payload:{options,duration_seconds:180,seconds_per_image:60,unit_estimate_microusd:10000,cost_note:'Test estimate',prompts:['French romantic anime artwork, scene 1','French romantic anime artwork, scene 2','French romantic anime artwork, scene 3']}}];
   await route.fulfill({status:201,json:records[0]});
  }else await route.fulfill({json:records});
 });
 await page.goto('/');await page.getByLabel('Studio access token').fill(token);await page.getByRole('button',{name:'Open workspace'}).click();await expect(page.getByRole('heading',{name:'Your next great production starts here.'})).toBeVisible();
 await page.goto(`/songs/${song.id}`);
 await expect(page.getByLabel('Image count',{exact:true})).toHaveValue('1');
 await expect(page.getByRole('combobox',{name:'Image style',exact:true})).toHaveValue('realistic');
 await expect(page.getByLabel('VFX preset',{exact:true})).toHaveValue('auto');
 await page.getByLabel('VFX intensity',{exact:true}).selectOption('medium');
 await page.getByLabel('Camera motion',{exact:true}).selectOption('slow_zoom');
 await page.getByLabel('Image transition',{exact:true}).selectOption('crossfade');
 await page.getByRole('combobox',{name:'Approved song master',exact:true}).selectOption(version);
 await page.getByLabel('Image count',{exact:true}).fill('3');
 await page.getByRole('combobox',{name:'Image style',exact:true}).selectOption('anime');
 await page.getByRole('combobox',{name:'Song-video mood',exact:true}).selectOption('romantic');
 await page.getByLabel('Culture / regional aesthetics').fill('French Riviera');
 await page.getByRole('button',{name:'Plan song video & image cost'}).click();
 await expect.poll(()=>options?.image_count).toBe(3);expect(options?.image_style).toBe('anime');expect(options?.mood).toBe('romantic');
 expect(options?.vfx_preset).toBe('auto');expect(options?.vfx_intensity).toBe('medium');
 expect(options?.camera_motion).toBe('slow_zoom');expect(options?.image_transition).toBe('crossfade');
 await expect(page.getByText('180.00 seconds total · about 60.00 seconds per image · 1080p',{exact:true})).toBeVisible();
 await expect(page.getByRole('button',{name:'Approve images & create song video'})).toBeVisible();
 await page.screenshot({path:'test-results/song-video-options.png',fullPage:true});
 await page.setViewportSize({width:390,height:844});expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
});

