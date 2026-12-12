import { useState } from 'react';
import { useQuery,useMutation,useQueryClient } from '@tanstack/react-query';
import { useSearchParams } from 'react-router-dom';
import { api } from '../api';
import { downloadFile } from './Lyrics';
import { Button,ErrorNotice,PageHeading } from '../components/ui';
type Call={id:string;job_id:string;platform:string;endpoint:string;content_type:string;checksum:string;size:number;summary:unknown;status:string;http_status:number|null;created_at:string};
type Cleanup={id:string;status:string;error:string|null;payload:{counts:Record<string,number>}};
export default function ModelInputs(){
 const [params]=useSearchParams();const job=params.get('job_id');const [offset,setOffset]=useState(0);const cache=useQueryClient();const [error,setError]=useState<unknown>();
 const calls=useQuery({queryKey:['model-inputs',job,offset],queryFn:()=>api<Call[]>(`/model-inputs?offset=${offset}${job?'&job_id='+encodeURIComponent(job):''}`),refetchInterval:5000});
 const cleanups=useQuery({queryKey:['artifact-deletions'],queryFn:()=>api<Cleanup[]>('/artifact-deletions')});
 const retry=useMutation({mutationFn:(id:string)=>api(`/artifact-deletions/${id}/retry`,{method:'POST'}),onSuccess:()=>cache.invalidateQueries({queryKey:['artifact-deletions']})});
 return <><PageHeading eyebrow='PROVIDER TRANSPARENCY' title='Model inputs' description='Saved outgoing requests for lyrics, music, images, video and lip sync. API keys and authorization headers are excluded.'/><ErrorNotice error={calls.error||error||retry.error}/>
 <section className='panel direction-panel'><p>New model requests are saved before sending. Full request downloads include text and image/audio reference bytes. Older requests may have proposal snapshots, but their original wire bodies cannot be recovered retroactively.</p>{calls.data?.map(row=><article className='reference-card' key={row.id}><h3>{row.platform} · {row.status}{row.http_status?' · HTTP '+row.http_status:''}</h3><p className='mono' style={{overflowWrap:'anywhere'}}>{row.endpoint}</p><p>{new Date(row.created_at).toLocaleString()} · Job {row.job_id} · {row.size.toLocaleString()} bytes</p><details><summary>View sent inputs</summary><pre style={{whiteSpace:'pre-wrap',overflowWrap:'anywhere',maxHeight:'32rem',overflow:'auto'}}>{JSON.stringify(row.summary,null,2)}</pre></details><Button variant='outline' onClick={()=>downloadFile(`/model-inputs/${row.id}/body`,`model-input-${row.id}.bin`).catch(setError)}>Download full request body</Button><small className='mono'>SHA-256 {row.checksum}</small></article>)}{calls.data?.length===0&&<p>No recorded model requests yet.</p>}<div className='direction-actions'><Button variant='ghost' disabled={!offset} onClick={()=>setOffset(Math.max(0,offset-50))}>Newer inputs</Button><Button variant='ghost' disabled={(calls.data?.length||0)<50} onClick={()=>setOffset(offset+50)}>Older inputs</Button></div></section>
 {cleanups.data?.some(row=>row.status!=='succeeded')&&<section className='panel direction-panel'><h2>Pending media cleanup</h2>{cleanups.data.filter(row=>row.status!=='succeeded').map(row=><article key={row.id}><p>{row.error}</p><Button disabled={retry.isPending} onClick={()=>retry.mutate(row.id)}>Retry file cleanup</Button></article>)}</section>}</>;
}
