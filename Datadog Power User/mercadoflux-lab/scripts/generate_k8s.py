"""Regenera manifestos didáticos a partir de definições simples. Executar na raiz."""
from pathlib import Path
import yaml

namespace = 'mercadoflux'
objects = []

def add(kind,name,spec=None,labels=None,**kwargs):
    doc = {'apiVersion': 'apps/v1' if kind=='Deployment' else 'v1', 'kind':kind, 'metadata':{'name':name, 'namespace':namespace}}
    if labels:doc['metadata']['labels']=labels
    if spec is not None:doc['spec']=spec
    doc.update(kwargs)
    objects.append(doc)

objects.append({'apiVersion':'v1','kind':'Namespace','metadata':{'name':namespace}})
config = {
    'PG_HOST':'postgres', 'PG_PORT':'5432', 'PG_USER':'lab',
    'REDIS_URL':'redis://redis:6379/0',
    'CATALOG_URL':'http://catalog:8001','PAYMENT_URL':'http://payment:8003',
    'ORDERS_URL':'http://orders:8002','WORKER_URL':'http://worker:8005',
    'SHIPPING_URL':'http://shipping:8006',
    'SPRING_DATASOURCE_URL':'jdbc:postgresql://postgres:5432/paymentsdb',
    'SPRING_DATASOURCE_USERNAME':'lab',
    'RUM_CLIENT_TOKEN':'','RUM_APPLICATION_ID':'', 'RUM_SITE':'datadoghq.com'
}
objects.append({'apiVersion':'v1','kind':'ConfigMap','metadata':{'name':'app-config','namespace':namespace},'data':config})
objects.append({'apiVersion':'v1','kind':'Secret','metadata':{'name':'lab-secrets','namespace':namespace},'type':'Opaque','stringData':{
    'PG_PASSWORD':'labpass','LAB_TOKEN':'local-lab-token','RABBITMQ_URL':'amqp://lab:labpass@rabbitmq:5672/'}})

def from_secret(k,key=None):
    return {'name':k,'valueFrom':{'secretKeyRef':{'name':'lab-secrets','key':key or k}}}

def svc(name, ports):
    add('Service',name,{'selector':{'app':name},'ports':[{'name': label,'port':port,'targetPort':port} for label,port in ports]})

def dep(name, image, ports, request_mem='96Mi', cpu='50m',env=None,env_from=False,volumes=None,mounts=None,probes=True):
    labels={'app':name}
    cont={'name':name, 'image':image,'imagePullPolicy':'IfNotPresent',
          'ports':[{'containerPort':p,'name':label} for label,p in ports],
          'resources':{'requests':{'cpu':cpu,'memory':request_mem},'limits':{'memory':{'payment':'900Mi','rabbitmq':'900Mi','prometheus':'600Mi','postgres':'500Mi','orders':'550Mi','shipping':'600Mi'}.get(name,'350Mi')}}}
    if env_from:cont['envFrom']=[{'configMapRef':{'name':'app-config'}},{'secretRef':{'name':'lab-secrets'}}]
    if env is not None:cont['env']=env
    if mounts:cont['volumeMounts']=mounts
    if probes:
        port=ports[0][1]
        cont['readinessProbe']={'httpGet':{'path':'/health','port':port},'initialDelaySeconds':{'payment':30,'shipping':10}.get(name,3),'periodSeconds':5,'failureThreshold':15}
    pod={'containers':[cont]}
    if volumes:pod['volumes']=volumes
    add('Deployment',name,{'replicas':1,'selector':{'matchLabels':labels},'template':{'metadata':{'labels':labels},'spec':pod}})
    svc(name,ports)

configvol=[{'name':'initdb','configMap':{'name':'postgres-init'}},{'name':'pgdata','emptyDir':{}}]
dep('postgres','postgres:16-alpine',[('sql',5432)],'160Mi',env=[{'name':'POSTGRES_USER','value':'lab'},from_secret('POSTGRES_PASSWORD','PG_PASSWORD')],volumes=configvol,mounts=[{'name':'initdb','mountPath':'/docker-entrypoint-initdb.d','readOnly':True},{'name':'pgdata','mountPath':'/var/lib/postgresql/data'}],probes=False)
dep('redis','redis:7-alpine',[('redis',6379)],'50Mi',probes=False)
dep('rabbitmq','rabbitmq:3.13-management-alpine',[('amqp',5672),('management',15672)],'225Mi',env=[{'name':'RABBITMQ_DEFAULT_USER','value':'lab'},{'name':'RABBITMQ_DEFAULT_PASS','value':'labpass'}],probes=False)
dep('prometheus','prom/prometheus:v3.4.1',[('ui',9090)],'128Mi',volumes=[{'name':'config','configMap':{'name':'prometheus-config'}}],mounts=[{'name':'config','mountPath':'/etc/prometheus/prometheus.yml','subPath':'prometheus.yml','readOnly':True}],probes=False)
# Schema migration also runs when reusing an existing Postgres PVC.
objects.append({
    'apiVersion':'batch/v1','kind':'Job',
    'metadata':{'name':'db-migrate','namespace':namespace},
    'spec':{'backoffLimit':6,'template':{'spec':{
        'restartPolicy':'OnFailure',
        'containers':[{'name':'migration','image':'postgres:16-alpine',
            'command':['sh','-ec', 'until pg_isready -h postgres -U lab; do sleep 2; done; psql -v ON_ERROR_STOP=1 -h postgres -U lab -d postgres -f /scripts/migrate.sql'],
            'env':[{'name':'PGPASSWORD','valueFrom':{'secretKeyRef':{'name':'lab-secrets','key':'PG_PASSWORD'}}}],
            'volumeMounts':[{'name':'script','mountPath':'/scripts','readOnly':True}]}],
        'volumes':[{'name':'script','configMap':{'name':'db-migration'}}]
    }}}
})
for name, port, mem in [('web',8000,'90Mi'),('catalog',8001,'70Mi'),('orders',8002,'200Mi'),('payment',8003,'400Mi'),('shipping',8006,'160Mi'),('worker',8005,'70Mi')]:
    env=[]
    if name=='payment':env.append(from_secret('SPRING_DATASOURCE_PASSWORD','PG_PASSWORD'))
    if name=='worker':
        dep(name,f'mercadoflux/{name}:2.0',[('admin',port),('metrics',9091)],mem,env=env,env_from=True)
    else:dep(name,f'mercadoflux/{name}:2.0',[('http',port)],mem,env=env,env_from=True)

Path('k8s/base/all.yaml').write_text(yaml.safe_dump_all(objects,sort_keys=False,allow_unicode=True))
print(f'{len(objects)} Kubernetes resources in k8s/base/all.yaml')
