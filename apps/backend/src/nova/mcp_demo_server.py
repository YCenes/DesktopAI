"""Fixed SDK stdio server. Static example data only; no CAN runtime/credentials."""
import anyio
import mcp_types as types
from mcp.server import Server
from mcp.server.stdio import stdio_server
from nova.domain.mcp import INPUTS,definition,validate_value

DATA={
 'memory_basics':('RAM temel bilgileri','Kısa bir ölçüm kalıcı darboğaz kanıtı değildir. Kullanılabilir RAM ile boş RAM farklı kavramlardır.'),
 'storage_basics':('Disk kapasitesi','Kullanılabilir alan ve toplam kapasite farklıdır. Bu örnek kataloğu diskinizi ölçmez.'),
 'power_basics':('Pil bilgileri','Pil bulunmayabilir veya yüzde bilgisi alınamayabilir. Bilinmeyen değer sıfır kabul edilmez.'),
}
async def listing(ctx,params):
    if params and params.cursor:raise ValueError('Cursor unsupported')
    return types.ListToolsResult(tools=[types.Tool.model_validate(definition(n)) for n in INPUTS])
async def call(ctx,params):
    name=params.name
    if name not in INPUTS:raise ValueError('Unknown tool')
    args=validate_value(params.arguments,INPUTS[name])
    if name=='search_topics':
        mapping={'memory':'memory_basics','storage':'storage_basics','power':'power_basics'}
        ids=list(DATA) if args['category']=='all' else [mapping[args['category']]]
        data=dict(ids=ids[:args['limit']],data_origin='demo')
    else:
        title,advice=DATA[args['topic_id']];data=dict(topic_id=args['topic_id'],title=title,advice=advice,data_origin='demo')
    return types.CallToolResult(content=[],structured_content=data,is_error=False)
async def main():
    server=Server('CAN örnek destek kataloğu',version='1.0.0',on_list_tools=listing,on_call_tool=call)
    async with stdio_server() as (read,write):
        await server.run(read,write,server.create_initialization_options())
if __name__=='__main__':anyio.run(main)
