import {createClient, type Issue} from '@bloodstride-labs/forgestride'
const github=await createClient()
const info=await github.repo('Bloodstride-Labs','bloodframe')
const name:string=info.data.full_name
for await (const item of github.issues('Bloodstride-Labs','bloodframe',{per_page:3},1)) {
  const issue:Issue=item
  console.log(name,issue.title)
}
// @ts-expect-error only declared HTTP verbs are supported
await github.request('UNKNOWN',['repos'])

for await(const c of github.contributors('Bloodstride-Labs','bloodframe',{anon:1},2)){
  const total:number=c.contributions
  console.log(c.login ?? 'Anonymous',total)
}

const report=await github.contributorReport(['org/one','org/two'],{requestBudget:2,maxPages:1})
const limited:boolean=report.truncated
console.log(limited,report.accounts,report.anonymous)

await github.contributorReport(['org/a'], {conditional:true})
github.clearContributorCache()

const snapshot = await github.getWithRetry<{name:string}>(['repos','org','a'],{maxAttempts:2,maxWaitSeconds:1})
console.log(snapshot.data?.name)

const latestRelease=await github.release('org','r')
for await(const asset of github.releaseAssets('org','r',latestRelease.data.id)){
  const name:string=asset.name
  console.log(name,asset.size,asset.digest)
}

const pr=await github.pullSummary('org','r',1)
for(const file of pr.files)console.log(file.filename)
for await(const review of github.pullReviews('org','r',1))console.log(review.state)

const board=await github.opportunities(['org/repo'],{requestBudget:2})
for(const task of board.tasks)console.log(task.repository,task.number)

const checks=await github.checkSummary('org','r','0'.repeat(40))
for(const job of checks.runs)console.log(checks.state,job.name)

const history=await github.workflowJobs('org','r',9,{filter:'all',maxPages:2})
for(const job of history.jobs)console.log(job.name,job.conclusion)

for await(const page of github.attemptPages('org','repo',123,{through:2,requests:1}))console.log(page.next)
