import {expect,it} from 'vitest';
import {decodeRouting,proposalAction} from '../src/routing';
import {decodeChat} from '../src/chat';
import {reply} from './chatFixtures';
const base={schema_version:1,source:'rule'};
it.each([
  {...base,kind:'local_answer',intent:'arithmetic'}, {...base,kind:'conversation'},
  {...base,kind:'tool_request',tool_id:'windows.open_app',arguments:{app_id:'windows.notepad'}},
  {...base,kind:'clarification',reason:'unresolved_reference',missing_fields:['app']},
  {...base,kind:'unsupported',reason:'unsupported_target'},
])('beş kapalı variant doğrulanır',value=>expect(decodeRouting(value)).toEqual(value));
it.each([
  {...base,kind:'execute'}, {...base,kind:'conversation',approved:true},
  {...base,kind:'local_answer',intent:'arithmetic',source:'model'},
  {...base,kind:'tool_request',tool_id:'grant_application_permission',arguments:{}},
  {...base,kind:'tool_request',tool_id:'windows.open_app',arguments:{app_id:'windows.chrome'}},
  {...base,kind:'tool_request',tool_id:'windows.open_app',arguments:{app_id:'windows.notepad',path:'cmd.exe'}},
  {...base,kind:'tool_request',tool_id:'windows.open_file',arguments:{}},
  {...base,kind:'clarification',reason:'guess',missing_fields:['app']},
  {...base,kind:'clarification',reason:'missing_argument',missing_fields:[]},
  {...base,kind:'conversation',schema_version:true},
])('sahte yetki, araç veya variant reddedilir',value=>expect(()=>decodeRouting(value)).toThrow());
it('model metadata ayrı kalır; legacy cloud action yetkisi açılmaz',()=>{
  const route=decodeRouting({...base,source:'model',kind:'tool_request',tool_id:'windows.open_app',arguments:{app_id:'windows.notepad'}});
  expect(decodeChat(reply('id',{routing:route}),'id').routing).toEqual(route);
  if(route.kind!=='tool_request')throw new Error('fixture');
  const action=proposalAction(route,'00000000-0000-0000-0000-000000000001','00000000-0000-0000-0000-000000000002');
  expect(action.scope).toBe('windows.apps');expect(Object.keys(action).sort()).toEqual(['action_id','arguments','scope','task_id','tool_id']);
});
