import {readFile} from 'node:fs/promises';
import assert from 'node:assert/strict';
import Ajv2020 from 'ajv/dist/2020.js';
import addFormats from 'ajv-formats';
const base=process.env.PARKVISION_API_URL??'http://127.0.0.1:5186';
const spec=JSON.parse(await readFile('public/v1/openapi.json'));
const ajv=new Ajv2020({strict:false,allErrors:true,logger:false});addFormats(ajv);
const validator=name=>ajv.compile({components:spec.components,$ref:`#/components/schemas/${name}`});
async function checked(path,name,status=200,headers={}) {const r=await fetch(base+path,{headers});assert.equal(r.status,status);const body=await r.json();const v=validator(name);assert(v(body),JSON.stringify(v.errors));return {r,body};}
const {body:page}=await checked('/api/v1/parkings','ParkingPage');assert(page.items.length>=2);
for(const parking of page.items) {
 const token='~'+Buffer.from(parking.id,'utf8').toString('base64url');
 const {body:detail}=await checked('/api/v1/parkings/'+token,'ParkingDto');assert.equal(detail.id,parking.id);
 const {r,body:map}=await checked(detail.map_url,'PublicMap');assert.equal(map.parking_id,parking.id);
 const cached=await fetch(base+detail.map_url,{headers:{'If-None-Match':r.headers.get('etag')}});assert.equal(cached.status,304);
 assert.equal((await fetch(base+detail.map_url+'/geojson')).status,409);
}
const error=await checked('/api/v1/parkings/not-a-token','ProblemDetails',400);assert.equal(error.body.code,'invalid_request');assert(error.body.trace_id);
for(const query of ['limit=101','limit=abc','limit=2147483648','limit=','limit=1.5','longitude=garbage&latitude=51&radius_m=10','longitude=17&latitude=garbage&radius_m=10','longitude=17&latitude=51&radius_m=abc','longitude=17&latitude=51&radius_m=2147483648']) {
 const {r,body}=await checked('/api/v1/parkings?'+query,'ProblemDetails',400);
 assert.equal(r.headers.get('content-type')?.split(';')[0],'application/problem+json');assert.equal(body.code,'invalid_request');assert(body.trace_id);
}
for(const accept of ['application/json','application/problem+json','text/plain','application/xml']) {
 for(const path of ['/api/v1/parkings?limit=abc','/api/v1/parkings?limit=0','/api/v1/parkings?limit=101','/api/v1/parkings?bbox=NaN,0,1,1','/api/v1/parkings?q=','/api/v1/parkings?cursor=forged','/api/v1/parkings/raw']) {
  const {r,body}=await checked(path,'ProblemDetails',400,{Accept:accept});
  assert.equal(r.headers.get('content-type')?.split(';')[0],'application/problem+json');assert.equal(body.code,'invalid_request');assert(body.trace_id);
 }
}
assert.match(spec.openapi,/^3\.1\./);
const bridge=JSON.parse(await readFile('design/openapi.json'));assert.equal(bridge.components.schemas.StreamRef.properties.sequence.type,'string');assert(bridge.components.schemas.StreamRef.required.includes('cursor'));assert(bridge.components.schemas.BridgePublication.required.includes('installation_epoch'));
console.log('HTTP payloads match emitted OpenAPI; IDs, nullable fields, enums, errors, cursor/decimal-string design and ETag verified.');
