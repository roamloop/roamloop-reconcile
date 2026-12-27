#!/usr/bin/env node
import fs from 'node:fs'
import {parseArgs} from 'node:util'
import './engine.js'
import './example.js'
const {maxBytes,decode,analyze,summary} = globalThis.CancelScan
const demo = globalThis.CancelExample
const help = `Scan local Shopify and ShipBob CSV exports. Only aggregate counts go to stdout.
  node scan/scan.mjs --demo
  node scan/scan.mjs --shopify shop.csv --shipbob shipments.csv --single-store --key name
  --key name | id | digits   Exact Name, exact Id, or Shopify #123 against 123.
  --mdy                       Interpret ShipBob slash dates as M/D/YYYY UTC.
Input must be one confirmed shop and one matching channel. No networks or writes.
0 = processed, 2 = invalid, 3 = no matched cancellations. No exit code authorizes an action.`
function load(path, file) {
  try {
    const stat = fs.lstatSync(path)
    if (!stat.isFile() || stat.size > maxBytes) throw new Error()
    return decode(fs.readFileSync(path),file)
  } catch(err) {
    if (err.file) throw err
    throw Object.assign(new Error(), {code:'file',file})
  }
}
try {
  const bool = {type:'boolean'}, str = {type:'string'}
  const {values:a, tokens} = parseArgs({options:{demo:bool,help:bool,shopify:str,shipbob:str,
    key:str,'single-store':bool,mdy:bool},tokens:true})
  if (tokens.length !== new Set(tokens.map(t=>t.name)).size) throw new Error()
  if (a.help || !tokens.length) console.log(help)
  else {
    if (a.demo ? tokens.length !== 1 : !(a.shopify && a.shipbob && a['single-store'] && a.key)) throw new Error()
    const shop = a.demo ? demo.shop : load(a.shopify,'shopify')
    const wh = a.demo ? demo.warehouse : load(a.shipbob,'shipbob')
    const data = analyze(shop,wh,{oneStore:true,key:a.demo?'name':a.key,mdy:!!a.mdy})
    const match = (text, ref) => text.replaceAll('\r\n','\n').trim() === ref.trim()
    const sample = !!a.demo || match(shop,demo.shop) || match(wh,demo.warehouse)
    console.log(JSON.stringify(summary(data,new Map(),sample),null,2))
    if (data.usable !== 'observations') process.exitCode = 3
  }
} catch(error) {
  const known = Object.hasOwn(error,'file')
  console.error(JSON.stringify({error:known?error.code:'usage',input:known?error.file:null,
    record:error.row||null,help:'node scan/scan.mjs --help'}))
  process.exitCode = 2
}
