import {createClient} from '../web/forgestride.mjs'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'

const {body, headers, page, resume} = JSON.parse(readFileSync(0, 'utf8'))
let calls = 0
const api = await createClient({fetch: async url => {
  assert.equal(++calls, 1)
  assert.equal(new URL(url).searchParams.get('page'), String(page))
  assert.equal(new URL(url).pathname, '/repos/example/demo/actions/runs/123/attempts/1/jobs')
  return Response.json(body, {headers})
}})
try {
  const results = []
  for await (const batch of api.attemptPages('example','demo',123,{through:1,requests:1,resume}))
    results.push(batch)
  console.log(JSON.stringify({calls, ...results[0]}))
} catch (error) {
  console.log(JSON.stringify({calls, error:error.message}))
}
