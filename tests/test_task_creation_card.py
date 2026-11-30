"""Exercise the actual admin form and its additive service request in a small DOM."""
from pathlib import Path
import shutil
import subprocess
import unittest


class TaskCreationCardTests(unittest.TestCase):
    def test_new_task_form_drafts_retries_and_existing_task_editing(self):
        program=r'''
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
class Element {
 constructor(tag='element'){this.tagName=tag;this.children=[];this.attributes={};this.listeners={};this.style={setProperty(){}};this.dataset={};this.textContent='';this.value='';}
 append(...items){this.children.push(...items);}
 replaceChildren(...items){this.children=[...items];}
 attachShadow(){return this.shadowRoot=new Element('shadow');}
 setAttribute(key,value){this.attributes[key]=value;}
 addEventListener(name,handler){this.listeners[name]=handler;}
 focus(){this.focused=true;}
 set innerHTML(value){throw Error('Names must remain literal text');}
}
const registry=new Map();let uuid=0;
const context=vm.createContext({HTMLElement:Element,document:{createElement:tag=>new Element(tag)},
 crypto:{randomUUID:()=>`aaaaaaaa-bbbb-cccc-dddd-${String(++uuid).padStart(12,'0')}`},
 customElements:{get:key=>registry.get(key),define:(key,value)=>registry.set(key,value)},window:{}});
vm.runInContext(fs.readFileSync(process.argv[1],'utf8'),context);
const original=[{id:'task01',entity:'input_number.luf_player1_original_week',name:'Existing',player:'player1',xp:15,days:127,configured_days:127,once:false,progress:3,revision:''}];
const calls=[];let fail=false;
const hass={user:{is_admin:true},services:{level_up_family:{create_task:{}}},states:{
 'sensor.luf_family':{state:'2',attributes:{players:[{id:'player1',name:'One',active:true,reward_entity:'input_text.one_reward'},{id:'player2',name:'Two',active:true,reward_entity:'input_text.two_reward'}]}},
 'sensor.luf_task_defaults':{state:'1',attributes:{revision:0}},
 'sensor.luf_task_catalog':{state:'1',attributes:{tasks:structuredClone(original)}},
 'input_boolean.luf_maintenance':{state:'off'}},
 callWS:async request=>{
  calls.push(request);
  if(request.domain==='level_up_family'){
   assert.equal(request.service,'create_task');assert.equal(request.return_response,true);
   if(fail){fail=false;throw Error('Temporary failure');}
   const d=request.service_data;
   const added={id:'task21',entity:'input_number.luf_player2_task21_week',name:d.name,player:d.player_id,xp:d.xp,days:124,configured_days:d.days,once:d.once,progress:0,revision:''};
   hass.states['sensor.luf_task_catalog'].attributes.tasks.push(added);
   hass.states['sensor.luf_task_defaults'].attributes.revision=1;
   return {response:{ok:true,task_id:added.id}};
  }
  assert.equal(request.domain,'script');assert.equal(request.service,'luf_configurar_tarea');return {response:{ok:true}};
 }};
const Card=registry.get('level-up-family-admin'),card=new Card();card.setConfig({});card.hass=hass;
function nodes(el){return [el,...el.children.flatMap(nodes)];}
(async()=>{
 assert(card.ruleFields.every(f=>f.disabled),'Existing progressed task keeps rules locked');
 assert.equal(card.taskName.disabled,false);
 card.newTask.listeners.click();assert.equal(card.creating,true);assert.equal(card.taskName.value,'');
 assert(card.taskName.focused);assert.equal(card.save.textContent,'Crear tarea');
 assert(card.dayInputs.every(i=>!i.checked));assert(card.ruleFields.every(f=>!f.disabled));
 card.taskName.value='Leer "nuevo" <b> & jugar';card.taskName.listeners.input();
 card.playerInput.value='player2';card.xp.value=23;card.dayInputs[2].checked=true;card.once.checked=true;
 card.hass={...hass};assert.equal(card.taskName.value,'Leer "nuevo" <b> & jugar');
 const request=card.creationRequest;
 card.newTask.listeners.click();assert.equal(card.creationRequest,request,'New must not discard a draft');
 fail=true;await card.saveTask();assert.equal(card.creating,true);assert.equal(card.creationRequest,request);
 assert(card.status.textContent.includes('Temporary failure'));
 await card.saveTask();assert.equal(card.creating,false);assert.equal(card.selected,'task21');
 assert.equal(calls.length,2);assert.equal(calls[0].service_data.request_id,calls[1].service_data.request_id);
 assert.deepEqual(JSON.parse(JSON.stringify(hass.states['sensor.luf_task_catalog'].attributes.tasks[0])),original[0]);
 const d=calls[1].service_data;assert.equal(d.player_id,'player2');assert.equal(d.name,'Leer "nuevo" <b> & jugar');
 assert.equal(d.xp,23);assert.equal(d.days,4);assert.equal(d.once,true);assert.equal(d.expected_revision,0);
 assert.equal(card.dayInputs[2].checked,true);assert.equal(card.save.textContent,'Guardar tarea');
 card.taskName.value='Renamed extra';await card.saveTask();assert.equal(calls[2].domain,'script');assert.equal(calls[2].service_data.task_id,'task21');
 card.newTask.listeners.click();card.taskName.value='Discard';card.taskName.listeners.input();
 card.discard.listeners.click();assert.equal(card.creating,false);assert.equal(calls.length,3);
 const missing=new Card();missing.setConfig({});missing.hass={...hass,services:{}};assert(missing.newTask.disabled);
 const child=new Card();child.setConfig({});child.hass={...hass,user:{is_admin:false}};
 assert(!nodes(child.shadowRoot).some(n=>n.tagName==='input'));
 hass.states['input_boolean.luf_maintenance'].state='on';card.hass=hass;assert(card.newTask.disabled);assert(card.save.disabled);
 console.log('Additive task form passed');
})().catch(error=>{console.error(error);process.exitCode=1;});
'''
        cards=Path(__file__).resolve().parent.parent/'config/www/level_up_family/level-up-family-cards.js'
        result=subprocess.run([shutil.which('node'),'-e',program,str(cards)],capture_output=True,text=True,encoding='utf-8',timeout=20)
        self.assertEqual(result.returncode,0,result.stderr or result.stdout)
