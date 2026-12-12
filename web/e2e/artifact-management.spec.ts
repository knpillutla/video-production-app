import {test,expect} from '@playwright/test';

test('artist and album deletion show dependencies before removing records',async({page,request})=>{
 const token=process.env.MUSICSTUDIO_API_TOKEN!;const headers={Authorization:`Bearer ${token}`};
 const title=`Delete E2E ${Date.now()}`;
 const artist=await(await request.post('/api/v1/performers',{headers,data:{name:title,performer_type:'band',members:[{name:'Original member'}]}})).json();
 await page.goto('/');await page.getByLabel('Studio access token').fill(token);await page.getByRole('button',{name:'Open workspace'}).click();await expect(page.getByRole('heading',{name:'Your next great production starts here.'})).toBeVisible();
 await page.goto(`/performers/${artist.id}`);await page.getByRole('button',{name:'Delete artist',exact:true}).click();
 await expect(page.getByRole('dialog')).toBeVisible();await expect(page.getByText('performer members: 1',{exact:true})).toBeVisible();
 await expect(page.getByRole('button',{name:'Permanently delete all dependencies'})).toBeDisabled();
 await page.getByLabel('Type the exact name to delete').fill(title);await page.screenshot({path:'test-results/delete-artifact.png',fullPage:true});await page.getByRole('button',{name:'Permanently delete all dependencies'}).click();await expect(page).toHaveURL(/\/performers$/);
 expect((await request.get(`/api/v1/performers/${artist.id}`,{headers})).status()).toBe(404);
 const song=await(await request.post('/api/v1/songs',{headers,data:{title:`Song ${title}`}})).json();
 await page.goto('/albums');await page.getByLabel('Album title',{exact:true}).fill(title);await page.getByRole('button',{name:'Create album',exact:true}).click();
 const panel=page.locator('section').filter({has:page.getByRole('heading',{name:title,exact:true})});await expect(panel).toBeVisible();await panel.getByLabel('Add or move song to this album').selectOption(song.id);await panel.getByRole('button',{name:'Add song to album'}).click();await expect(panel.getByRole('listitem').filter({hasText:`Song ${title}`})).toBeVisible();
 await panel.getByRole('button',{name:'Delete album',exact:true}).click();await expect(page.getByText('songs: 1',{exact:true})).toBeVisible();await page.getByLabel('Type the exact name to delete').fill(title);const deleted=page.waitForResponse(r=>r.request().method()==='DELETE'&&r.url().includes('/artifacts/albums/'));await page.getByRole('button',{name:'Permanently delete all dependencies'}).click();expect((await deleted).status()).toBe(200);await expect(panel).toHaveCount(0);
 expect((await request.get(`/api/v1/songs/${song.id}`,{headers})).status()).toBe(404);
 await page.goto('/model-inputs');await expect(page.getByRole('heading',{name:'Model inputs',exact:true})).toBeVisible();await page.setViewportSize({width:390,height:844});expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
});

