import {afterEach,expect,it,vi} from 'vitest';
import {cleanup,render,screen,fireEvent,waitFor} from '@testing-library/react';
vi.mock('../src/windows',()=>({listWindowsTasks:vi.fn(),createWindowsTask:vi.fn(),submitWindowsCommand:vi.fn(),decideWindowsApproval:vi.fn(),cancelWindowsTask:vi.fn()}));
import {listWindowsTasks,createWindowsTask,submitWindowsCommand,decideWindowsApproval} from '../src/windows';
import {WindowsPanel} from '../src/WindowsPanel';
import type {TaskProposal} from '../src/routing';
import {task} from './taskFixtures';
const proposal:TaskProposal={id:'request',text:'aç lütfen Notepad',route:{schema_version:1,source:'model',kind:'tool_request',tool_id:'windows.open_app',arguments:{app_id:'windows.notepad'}}};
afterEach(()=>{cleanup();vi.resetAllMocks();});
it('typed öneriyi göstermek task yaratmaz; ancak Görev oluştur typed endpoint kullanır',async()=>{
  vi.mocked(listWindowsTasks).mockResolvedValue([]);
  vi.mocked(createWindowsTask).mockImplementation(async action=>({...task(false),simulated:false,action,status:'failed',approval:null,result:null,error_code:'APP_DISABLED'}));
  render(<WindowsPanel connected proposal={proposal}/>);
  await screen.findByText(/Öneri: windows.open_app/);
  expect(createWindowsTask).not.toHaveBeenCalled();expect(decideWindowsApproval).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button',{name:'Görev oluştur'}));
  await waitFor(()=>expect(createWindowsTask).toHaveBeenCalledOnce());
  const sent=vi.mocked(createWindowsTask).mock.calls[0][0];
  expect(sent.tool_id).toBe('windows.open_app');expect(sent.arguments).toEqual({app_id:'windows.notepad'});
  expect(submitWindowsCommand).not.toHaveBeenCalled();expect(decideWindowsApproval).not.toHaveBeenCalled();
});
it('metin düzenlemesi model önerisini kaldırır; eski canonical hedef sessizce gönderilmez',async()=>{
  vi.mocked(listWindowsTasks).mockResolvedValue([]);
  render(<WindowsPanel connected proposal={proposal}/>);
  await screen.findByText(/Öneri: windows.open_app/);
  fireEvent.change(screen.getByLabelText('Windows komutunuz'),{target:{value:'onu aç'}});
  expect(screen.queryByText(/Öneri: windows.open_app/)).toBeNull();
  expect(createWindowsTask).not.toHaveBeenCalled();expect(decideWindowsApproval).not.toHaveBeenCalled();
});
