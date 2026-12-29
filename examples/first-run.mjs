import assert from 'node:assert/strict'
import { createClient } from '../web/forgestride.mjs'

const client = await createClient({
  fetch: async url => {
    assert.equal(new URL(url).searchParams.get('labels'), 'good first issue')
    return Response.json([
      {number: 15, pull_request: {}, assignees: []},
      {number: 16, assignees: [{login: 'reader'}]},
      {number: 17, assignees: []}
    ])
  }
})
const available = []
for await (const item of client.issues('example', 'demo', {labels: 'good first issue'})) {
  if (item.assignees.length === 0) available.push(item.number)
}
assert.deepEqual(available, [17])
console.log('Available issue ' + available[0])
