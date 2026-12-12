import {test,expect} from '@playwright/test';
import {fileURLToPath} from 'node:url';

test('one seven-member identity creates three format-specific productions',async({page,request})=>{
 test.setTimeout(90000);
 const headers={Authorization:`Bearer ${process.env.MUSICSTUDIO_API_TOKEN||'local-development-only'}`};
 const stamp=Date.now();
 const response=await request.post('/api/v1/performers',{headers,data:{name:`Phase 2 E2E Band ${stamp}`,performer_type:'band',culture:'Telugu',languages:['te'],members:Array.from({length:7},(_,i)=>({name:`Player ${i+1}`,role:i===0?'lead vocal':'instrumentalist',instruments:[i%2?'flute':'guitar']}))}});
 expect(response.status()).toBe(201);const artist=await response.json();
 await page.goto('/');await page.getByLabel('Studio access token').fill(process.env.MUSICSTUDIO_API_TOKEN||'local-development-only');await page.getByRole('button',{name:'Open workspace'}).click();
 await page.getByRole('heading',{name:'Your next great production starts here.'}).waitFor();
 await page.goto(`/performers/${artist.id}`);
 await page.getByRole('button',{name:'New identity version'}).click();
 await page.getByLabel('Reference permission evidence').fill('E2E-owned synthetic image fixture, not a real performer photograph.');
 for(let i=0;i<7;i++){
   await page.getByLabel(`Reference image for Player ${i+1}`,{exact:true}).setInputFiles(fileURLToPath(new URL('./fixtures/reference.png',import.meta.url)));
   await expect(page.locator('.identity-preview')).toHaveCount(i+1);
 }
 await page.getByRole('button',{name:'Approve identity version',exact:true}).click();
 await expect(page.getByText('This exact reference set is approved and immutable.',{exact:false})).toBeVisible();
 await page.screenshot({path:'test-results/phase2-identity.png',fullPage:true});
 const identities=await (await request.get(`/api/v1/performers/${artist.id}/identities`,{headers})).json();const identity=identities[0];expect(identity.status).toBe('approved');
 const projectIds:string[]=[];
 for(const format of ['studio_session','unplugged_concert','festival_concert']){
   await page.goto('/productions');await page.getByRole('button',{name:'New production',exact:true}).click();
   await page.getByLabel('Production type',{exact:true}).selectOption('artist');
   const title=`${format} ${stamp}`;await page.getByLabel('Production title').fill(title);
   await page.getByLabel('Production performer').selectOption(artist.id);
   await expect(page.getByLabel('Approved identity')).toHaveValue(identity.id);
   await page.getByLabel('Production format',{exact:true}).selectOption(format);
   await page.getByRole('button',{name:'Create production & Look Bible',exact:true}).click();
   await expect(page.getByRole('heading',{name:title,exact:true})).toBeVisible();
   const id=page.url().split('/').pop()!;projectIds.push(id);
   await page.getByRole('button',{name:'Approve Look Bible',exact:true}).click();
   await expect(page.getByLabel('Look Bible version')).toContainText('approved');
 }
 const looks=[];
 for(const id of projectIds){const project=await (await request.get(`/api/v1/productions/${id}`,{headers})).json();expect(project.identity_version_id).toBe(identity.id);looks.push((await (await request.get(`/api/v1/productions/${id}/looks`,{headers})).json())[0]);}
 expect(new Set(looks.map(l=>l.content.environment)).size).toBe(3);
 expect(new Set(looks.map(l=>l.content.members[0].costume)).size).toBe(3);
 for(const l of looks)expect(l.content.members.map((m:any)=>[m.member_id,m.role,m.instruments,m.reference_asset_id])).toEqual(looks[0].content.members.map((m:any)=>[m.member_id,m.role,m.instruments,m.reference_asset_id]));
 await page.getByRole('button',{name:'Load plan as an observation template'}).click();
 await page.getByText('Performer observations (7)',{exact:true}).click();
 await page.getByLabel(/^Observed costume for/).first().fill('Wrong costume');
 await page.getByLabel('Observed instruments',{exact:true}).first().fill('flute, violin');
 await page.getByLabel('Observed instruments',{exact:true}).first().press('Tab');await page.getByRole('button',{name:'Run continuity comparison'}).click();
 await expect(page.locator('.continuity-report').first()).toContainText('failed');
 await expect(page.locator('.continuity-report').first()).toContainText('Costume differs');
 await page.getByRole('button',{name:'Edit as a new look version'}).click();
 await page.getByRole('textbox',{name:'Environment',exact:true}).fill('Original alternate festival stage');
 await page.getByRole('button',{name:'Save new Look Bible version'}).click();
 await expect(page.getByLabel('Look Bible version')).toContainText('Version 2');
 await page.getByText('Performer observations (7)',{exact:true}).click();
 await page.evaluate(()=>scrollTo(0,0));
 await page.screenshot({path:'test-results/phase2-production.png',fullPage:true});
 await page.setViewportSize({width:390,height:844});expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
 await page.evaluate(()=>scrollTo(0,0));
 await page.screenshot({path:'test-results/phase2-mobile.png',fullPage:true});
});




