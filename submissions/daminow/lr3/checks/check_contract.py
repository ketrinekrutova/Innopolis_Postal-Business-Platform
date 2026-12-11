"""Валидация спецификации и положительных/отрицательных примеров. Не тест сервера."""
from pathlib import Path
from copy import deepcopy
import json
import yaml
from openapi_spec_validator import validate
from openapi_schema_validator import OAS30Validator

ROOT = Path(__file__).resolve().parents[1]
spec = json.loads((ROOT/'openapi.json').read_text())
validate(spec)
assert yaml.safe_load((ROOT/'openapi.yaml').read_text()) == spec
count = 2


def check(condition, label):
    global count
    if not condition:
        raise AssertionError(label)
    count += 1


def valid(schema, value):
    target = deepcopy(schema)
    target['components'] = spec['components']
    validator = OAS30Validator(target, format_checker=OAS30Validator.FORMAT_CHECKER)
    return not list(validator.iter_errors(value))


def schema(name):
    return {'$ref': '#/components/schemas/'+name}


operations = [(path,method,op) for path,methods in spec['paths'].items() for method,op in methods.items()]
check({op['operationId'] for _,_,op in operations} == {'createReturn','getReturn','requestCancellation'},'три операции')
check(len(operations)==3,'ровно три операции')
check(spec['security']==[{'bearerAuth':[]}],'Bearer обязателен')
for path,method,op in operations:
    content = op.get('requestBody',{}).get('content',{}).get('application/json')
    if content:
        check(valid(content['schema'],content['example']),op['operationId']+' запрос')
        check(not valid(content['schema'],{**content['example'],'tenant_id':'other'}),'запрет tenant из тела')
    for code,response in op['responses'].items():
        check(response['headers']['Cache-Control']['schema']['enum']==['no-store'],op['operationId']+' no-store '+code)
        content = response.get('content',{}).get('application/json',{})
        if 'example' in content:
            check(valid(content['schema'],content['example']),op['operationId']+' ответ '+code)
        for name,example in content.get('examples',{}).items():
            check(valid(content['schema'],example['value']),op['operationId']+' '+name)
    check('WWW-Authenticate' in op['responses']['401']['headers'],'challenge 401')
    for code in ['429','503']:
        check('Retry-After' in op['responses'][code]['headers'],'пауза '+code)
    for parameter in op.get('parameters',[]):
        if parameter['name'] in {'Idempotency-Key','return_id'}:
            example='abcdefab-1234-4567-89ab-abcdefabcdef'
            check(valid(parameter['schema'],example.upper()),'верхний регистр UUID')
            for bad in [example.replace('-',''),example+'\n','bad']:
                check(not valid(parameter['schema'],bad),'неверный UUID')
post=spec['paths']['/v1/returns']['post']
body=post['requestBody']['content']['application/json']['example']
for field in body:
    missing={k:v for k,v in body.items() if k!=field}
    check(not valid(schema('CreateReturn'),missing),'обязательное поле '+field)
for bad in ['123','١٢٣٤٥٦٧٨٩٠١٢٣٤','12345678901234\n',12345678901234]:
    check(not valid(schema('CreateReturn'),{**body,'shipment_id':bad}),'штрихкод ASCII')
for field in ['contract_id','branch_id']:
    for bad in ['','   ','x'*65]:
        check(not valid(schema('CreateReturn'),{**body,field:bad}),'граница '+field)
request={'expected_version':3,'reason_code':'CUSTOMER_REQUEST'}
for bad in [0,-1,True,'3',1.5,9223372036854775808]:
    check(not valid(schema('CancellationRequest'),{**request,'expected_version':bad}),'версия отмены')
check(not valid(schema('CancellationRequest'),{'expected_version':3}),'причина обязательна')
check(not valid(schema('CancellationRequest'),{**request,'reason_code':'OTHER'}),'известная причина')
get=spec['paths']['/v1/returns/{return_id}']['get']
examples=get['responses']['200']['content']['application/json']['examples']
available=examples['available']['value']
for name in ['pending','restricted']:
    check(not valid(schema('ReturnStatus'),{**examples[name]['value'],'financial':available['financial']}),'нет финансов '+name)
check(not valid(schema('ReturnStatus'),{k:v for k,v in available.items() if k!='financial'}),'AVAILABLE требует данные')
check(valid(schema('ReturnStatus'),{**available,'new_optional':'value'}),'совместимое поле ответа')
for bad in [-1,True,1.5,9223372036854775808]:
    check(not valid(schema('Money'),{'amount_minor':bad,'currency':'RUB'}),'сумма')
print(f'Проверок контракта: {count}; все пройдены.')
