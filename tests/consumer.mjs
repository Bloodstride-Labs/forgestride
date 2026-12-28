import assert from 'node:assert/strict'
import {createClient} from '@bloodstride-labs/forgestride'
const client=await createClient({fetch:async()=>new Response('{"id":42}')})
assert.equal((await client.repo('org','r')).data.id,42)
