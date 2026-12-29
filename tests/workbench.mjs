import assert from 'node:assert/strict'
import {readFile} from 'node:fs/promises'
import {execute} from '../web/workbench/operation.mjs'
import {config} from '../web/workbench/config.mjs'
const sample=Object.fromEntries(config.fields.map(f=>[f.id,f.value]))
const check=(values={})=>execute({...sample,sample:true,...values},url=>readFile(url))
const result=await check()
assert.ok(result.report!==undefined||result.file)

assert.equal(result.report.source,'simulated')
assert.equal(result.report.accounts[0].contributions,5)
assert.equal(result.stats.Anonymous,1)
assert.equal((await check({budget:1})).report.coverage[1].truncated,true)
await assert.rejects(check({repos:'org/a\norg/A'}))
await assert.rejects(check({repos:''}))

console.log('Forgestride workbench checks passed')

// Keep the README example executable from a fresh checkout.
await import('../examples/first-run.mjs')
