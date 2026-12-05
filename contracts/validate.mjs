import SwaggerParser from '@apidevtools/swagger-parser';
import {readFile} from 'node:fs/promises';
for(const f of ['design/openapi.json','public/v1/openapi.json']) {const d=JSON.parse(await readFile(f));await SwaggerParser.validate(d);console.log(`Valid OpenAPI: ${f}`);}
