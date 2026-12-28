import assert from 'node:assert/strict'
import { createClient, GitHubError } from '../web/forgestride.mjs'

const seen=[]
const replies=[]
const client=await createClient({token:'test-only',fetch:async(url,options)=>{
  seen.push({url,...options})
  return replies.shift()
}})
const json=(data,headers={},status=200)=>new Response(JSON.stringify(data),{status,headers})
replies.push(json([{number:1},{number:2,pull_request:{}}],{
  Link:'<https://api.github.com/repos/o/r/issues?page=2>; rel="next", <https://api.github.com/repos/o/r/issues?page=4>; rel="last"'
}),json([{number:3}]))
const issues=[]
for await(const value of client.issues('o','r',{labels:'help wanted/✓',per_page:2}))issues.push(value.number)
assert.deepEqual(issues,[1,3])
assert.equal(seen[0].url,'https://api.github.com/repos/o/r/issues?labels=help%20wanted%2F%E2%9C%93&per_page=2')
assert.equal(seen[1].url,'https://api.github.com/repos/o/r/issues?page=2')
assert.equal(seen[0].headers.Authorization,'Bearer test-only')
assert.equal(seen[0].redirect,'error')
replies.push(json({number:12},{},201),json({id:42},{},201))
await client.createIssue('o','r',{title:'Example'})
await client.comment('o','r',12,'Thanks')
assert.equal(seen[2].method,'POST')
assert.equal(seen[3].url,'https://api.github.com/repos/o/r/issues/12/comments')
assert.deepEqual(JSON.parse(seen[3].body),{body:'Thanks'})
replies.push(json({message:'slow down'},{'Retry-After':'60','X-RateLimit-Remaining':'0'},429))
await assert.rejects(client.repo('o','r'),e=>e instanceof GitHubError && e.status===429 && e.response.retryAfter==='60')
replies.push(new Response(null,{status:304}))
assert.equal((await client.request('GET',['repos','o','r'],{etag:'"abc"'})).status,304)
assert.equal(seen.at(-1).headers['If-None-Match'],'"abc"')
async function consume(it){for await(const item of it)assert.ok(item)}
for(const url of ['https://other.invalid/a','https://api.github.com/repos/o/r/pulls']){
  const start=seen.length
  replies.push(json([],{Link:'<'+url+'>; rel="next"'}))
  await assert.rejects(consume(client.pulls('o','r')),/GitHub API URL|Pagination loop/)
  assert.equal(seen.length,start+1)
}
assert.throws(()=>client.repo('..','r'))
assert.throws(()=>client.repo('o','a\nb'))
await assert.rejects(consume(client.issues('o','r',{per_page:101})))
assert.equal(replies.length,0)
console.log('GitHub REST reads, writes, encoding, pagination, ETag, limits and origin checks passed')

const roster=[]
const more={Link:'<https://api.github.com/repos/o/r/contributors?page=2>; rel="next"'}
replies.push(json([{login:'tester',contributions:5}],more),json([{contributions:1}]))
for await(const item of client.contributors('o','r',{anon:1},2))roster.push(item.login??'Anonymous')
assert.deepEqual(roster,['tester','Anonymous'])
assert.equal(seen.at(-2).url,'https://api.github.com/repos/o/r/contributors?anon=1')
replies.push(json([]))
for await(const unused of client.contributors('o','r'))assert.fail('expected empty list')
replies.push(json([{contributions:2}],more))
for await(const c of client.contributors('o','r',{},1))assert.equal(c.contributions,2)

{
  const {readFile}=await import('node:fs/promises')
  const fixture=JSON.parse(await readFile(new URL('./report.json',import.meta.url)))
  const pages=fixture.pages.slice(),calls=[]
  const api=await createClient({fetch:async (url,{method})=>{
    assert.equal(method,'GET')
    calls.push(url)
    const page=pages.shift()
    if(page.status===204)return new Response(null,{status:204})
    return json(page.rows,page.next?{Link:'<'+page.next+'>; rel="next"'}:{})
  }})
  const result=await api.contributorReport(fixture.repositories,{requestBudget:3,maxPages:2})
  assert.deepEqual(result,fixture.expected)
  assert.equal(calls.length,3)
  assert.match(calls[0],/anon=1&per_page=100/)
  await assert.rejects(api.contributorReport(['org/a','ORG/A']))
  await assert.rejects(api.contributorReport(['org/a'],{requestBudget:0}))
  assert.equal(calls.length,3)
  pages.push(fixture.pages[0],{status:204})
  const limited=await api.contributorReport(['org/a','org/b'],{maxPages:1})
  assert.deepEqual(limited.coverage.map(x=>x.truncated),[true,false])
  pages.push({status:204})
  assert.deepEqual((await api.contributorReport(['org/c'])).accounts,[])
  pages.push({rows:[{id:1,contributions:3},{id:1,contributions:4}]})
  await assert.rejects(api.contributorReport(['org/a']),/repeated/)
  pages.push({rows:[{id:3,contributions:Number.MAX_SAFE_INTEGER}]},{rows:[{id:3,contributions:1}]})
  await assert.rejects(api.contributorReport(['org/a','org/b']),/overflowing/)
  pages.push({rows:[],next:'https://api.github.com/repos/org/a/contributors?anon=1&per_page=100'})
  await assert.rejects(api.contributorReport(['org/a']),/loop/)
  console.log('Cross-repository totals, caps, loops and overflow passed')
}

{
  const {readFile}=await import('node:fs/promises')
  const rows=JSON.parse(await readFile(new URL('./conditional.json',import.meta.url)))
  const calls=[]
  async function transport(url,{headers}){
    const row=rows.shift()
    assert.equal(headers['If-None-Match'],row.expected)
    calls.push(url)
    const meta={}
    if(row.next)meta.Link='<https://api.github.com/repos/o/r/contributors?page=2>; rel="next"'
    if(row.tag)meta.ETag=row.tag
    if(row.skip)meta['Cache-Control']='private, no-store'
    return row.status===304?new Response(null,{status:304}):json([{contributions:row.count}],meta)
  }
  const a=await createClient({token:'fixture-a',fetch:transport})
  const b=await createClient({token:'fixture-b',fetch:transport})
  const read=async client=>(await client.contributorReport(['o/r'],{conditional:true})).anonymous
  for(const total of [3,6,6,3,8])assert.equal(await read(a),total)
  assert.equal(calls.length,9)
  for(const total of [1,3,3])assert.equal(await read(b),total)
  b.clearContributorCache()
  await assert.rejects(read(b),/304 without/)
  assert.equal(rows.length,0)
  console.log('Conditional snapshots, page changes, isolation and eviction passed')
}

{
  const pending=[],calls=[]
  const sdk=await createClient({fetch:async(url,opts)=>{
    calls.push(opts)
    return pending.shift()
  }})
  const path=['repos','org','a']
  pending.push(json({}, {'Retry-After':'0'},429),json({ok:true}))
  assert.deepEqual((await sdk.getWithRetry(path)).data,{ok:true})
  assert.equal(calls.length,2)
  for(const write of [()=>sdk.createIssue('org','a',{title:'test'}),()=>sdk.comment('org','a',1,'text')]){
    const before=calls.length
    pending.push(json({}, {'Retry-After':'60'},403))
    await assert.rejects(write(),e=>e.status===403&&e.response.retryAfter==='60')
    assert.equal(calls.length,before+1)
  }
  pending.push(json({}, {'Retry-After':'31'},429),json({}, {},403))
  await assert.rejects(sdk.getWithRetry(path),e=>e.status===429)
  await assert.rejects(sdk.getWithRetry(path),e=>e.status===403)
  await assert.rejects(sdk.getWithRetry(path,{maxAttempts:0}))
  const hostile=[{contributions:1},{login:'a<b>&',contributions:4}]
  pending.push(json(hostile,{Link:'<https://api.github.com/repos/org/a/contributors?page=2>; rel="next"'}))
  const got=[]
  for await(const row of sdk.contributors('org','a',{anon:1},1))got.push(row)
  assert.deepEqual(got,hostile)
  assert.equal(calls.length,7)
  const controller=new AbortController()
  controller.abort()
  await assert.rejects(sdk.getWithRetry(path,{signal:controller.signal}),{name:'AbortError'})
  assert.equal(calls.length,7)
  for(const before of [true,false]){
    let hits=0
    const c=new AbortController()
    const client=await createClient({fetch:(_,opts)=>{
      hits++
      opts.signal.throwIfAborted()
      return new Promise((resolve,reject)=>opts.signal.addEventListener('abort',()=>reject(opts.signal.reason),{once:true}))
    }})
    if(before)c.abort()
    const read=client.request('GET',path,{signal:c.signal})
    if(!before)c.abort()
    await assert.rejects(read,{name:'AbortError'})
    assert.equal(hits,1)
  }
  const abort=new AbortController()
  pending.push(json({}, {'Retry-After':'25'},429))
  const delayed=sdk.getWithRetry(path,{signal:abort.signal})
  setTimeout(()=>abort.abort(),10)
  await assert.rejects(delayed,{name:'AbortError'})
  assert.equal(calls.length,8)
  console.log('Bounded reads, cancellation and single-attempt writes passed')
}

{
  const calls=[]
  const pages=[json({id:81}),json({id:81}),json([{name:'a'}],
    {Link:'<https://api.github.com/repos/o/r/releases/81/assets?page=2>; rel="next"'}),json([{name:'b'}])]
  const client=await createClient({fetch:async (url,opts)=>{calls.push([opts.method,url]);return pages.shift()}})
  const latest=await client.release('o','r')
  await client.release('o','r','versions/one')
  assert.ok(calls[0][1].endsWith('/releases/latest'))
  assert.ok(calls[1][1].endsWith('/releases/tags/versions%2Fone'))
  const names=[]
  for await(const asset of client.releaseAssets('o','r',latest.data.id,{},2))names.push(asset.name)
  assert.deepEqual(names,['a','b'])
  assert.throws(()=>client.releaseAssets('o','r',0))
  assert.throws(()=>client.release('o','r',' '))
  assert.deepEqual(calls.map(x=>x[0]),Array(4).fill('GET'))
}

{
  const info={head:{sha:'a'},base:{sha:'b'},changed_files:1}
  const pages=[info,[{filename:'a'}],[],info,info,[],[],{...info,head:{sha:'c'}}]
  const client=await createClient({fetch:async()=>json(pages.shift())})
  assert.deepEqual((await client.pullSummary('o','r',7)).truncated,[])
  await assert.rejects(client.pullSummary('o','r',7),/changed/)
  assert.throws(()=>client.pullReviews('o','r',0))
}

{
  const issue={number:5,state:'open',title:'Try',assignees:[]}
  const pages=[json([issue,issue,{...issue,number:6,pull_request:{}}],
    {Link:'<https://api.github.com/repos/a/b/issues?page=2>; rel="next"'}),
    json([{...issue,assignees:[{}]}])]
  const client=await createClient({fetch:async()=>pages.shift()})
  assert.deepEqual(await client.opportunities(['a/b','a/c'],{requestBudget:2}),{
    tasks:[{repository:'a/b',number:5,title:'Try'}],requests:2,incomplete:['a/b']})
  await assert.rejects(client.opportunities(['a/b','A/B']))
}

{
  const sha='a'.repeat(40)
  const row={id:1,name:'unit',head_sha:sha,status:'completed',conclusion:'success'}
  const cases=[[0,[],'empty'],[1,[row],'success'],[1,[{...row,conclusion:'skipped'}],'attention'],
    [1,[{...row,status:'queued',conclusion:null}],'pending'],[2,[row,row],'incomplete'],[2,[row],'incomplete']]
  for(const [total_count,check_runs,expected] of cases){
    const api=await createClient({fetch:async()=>json({total_count,check_runs})})
    assert.equal((await api.checkSummary('o','r',sha)).state,expected)
  }
  const api=await createClient({fetch:async()=>json({total_count:1,check_runs:[row]})})
  await assert.rejects(api.checkSummary('o','r','main'))
  await assert.rejects(api.checkSummary('o','r','b'.repeat(40)))
}

{
  const fixture=JSON.parse(await (await import('node:fs/promises')).readFile(new URL('./jobs.json',import.meta.url)))
  const link={Link:'<https://api.github.com/repos/o/r/actions/runs/9/jobs?page=2>; rel="next"'}
  const pages=[json(fixture[0],link),json(fixture[1]),json(fixture[0],link),
    json({total_count:0,jobs:[]}),json({jobs:[]}),json(fixture[0])]
  const client=await createClient({fetch:async()=>pages.shift()})
  const complete=await client.workflowJobs('o','r',9)
  assert.equal(complete.incomplete,false)
  assert.deepEqual(complete.jobs.map(x=>x.id),[41,42])
  assert.equal((await client.workflowJobs('o','r',9,{maxPages:1})).incomplete,true)
  assert.deepEqual((await client.workflowJobs('o','r',9)).jobs,[])
  await assert.rejects(client.workflowJobs('o','r',9))
  await assert.rejects(client.workflowJobs('o','r',10))
}

{
  const item={id:44,run_id:9,run_attempt:2,name:'test',status:'completed',conclusion:'success'}
  const data=[{total_count:0,jobs:[]},{total_count:1,jobs:[item]},{total_count:2,jobs:[item,item]}]
  const api=await createClient({fetch:async()=>json(data.shift())})
  const page=await api.attemptPages('org','lib',9,{through:2,requests:1}).next()
  const resume=page.value.next
  assert.equal(resume.attempt,2)
  await assert.rejects(api.attemptPages('org','other',9,{through:2,resume}).next())
  const last=await api.attemptPages('org','lib',9,{through:2,resume}).next()
  assert.equal(last.value.next,null)
  await assert.rejects(api.attemptPages('org','lib',9,{through:2,resume}).next())
}
