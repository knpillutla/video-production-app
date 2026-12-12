import { test, expect } from '@playwright/test';

test('cinematic composer direction is saved and can be selected for music', async ({page, request}) => {
 const token=process.env.MUSICSTUDIO_API_TOKEN || 'local-development-only';
 const headers={Authorization:`Bearer ${token}`};
 await page.goto('/');
 await page.getByLabel('Studio access token').fill(token);
 await page.getByRole('button',{name:'Open workspace'}).click();
 await expect(page.getByRole('heading',{name:'Your next great production starts here.'})).toBeVisible();
 await page.goto('/lyrics');
 const title=`Cinematic French ${Date.now()}`;
 await page.getByLabel('Lyrics title',{exact:true}).fill(title);
 await page.getByRole('combobox',{name:'Lyrics language',exact:true}).fill('fr');
 await page.getByLabel('Composer-inspired musical direction').selectOption('ar_rahman');
 await page.getByRole('button',{name:'Create lyrics document'}).click();
 await expect(page.getByRole('heading',{name:title})).toBeVisible();
 const id=page.url().split('/').pop();
 const saved=await (await request.get(`/api/v1/lyrics/${id}`,{headers})).json();
 expect(saved.language).toBe('fr');
 expect(saved.brief.composer_style).toBe('ar_rahman');
 const song=await (await request.post('/api/v1/songs',{headers,data:{title,language:'fr'}})).json();
 let choice='';
 await page.route(`**/api/v1/songs/${song.id}/generation-requests`, async route=>{
  if(route.request().method()==='POST'){
   choice=route.request().postDataJSON().composer_style;
   await route.fulfill({status:201,json:{id:crypto.randomUUID(),status:'proposed'}});
  }else await route.fulfill({json:[]});
 });
 await page.goto(`/songs/${song.id}`);
 await expect(page.getByLabel('Composer-inspired musical direction')).toHaveValue('inherit');
 await page.getByLabel('Composer-inspired musical direction').selectOption('thaman');
 await page.getByLabel('Music generation brief').fill('Cinematic soulful French melody with a memorable hummable hook');
 await page.getByLabel('Instrumental without sung lyrics').check();
 await page.getByLabel('Generation rights / license evidence').fill('Original licensed test fixture');
 await page.getByRole('button',{name:'Propose music generation',exact:true}).click();
 await expect.poll(()=>choice).toBe('thaman');
 await page.screenshot({path:'test-results/cinematic-music.png',fullPage:true});
 await page.setViewportSize({width:390,height:844});
 expect(await page.evaluate(()=>document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
});

