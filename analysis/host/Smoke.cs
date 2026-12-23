#if NATIVE_TEST
using System.Text.Json;
using Microsoft.Web.WebView2.Core;
namespace Xyz;
partial class MainWindow {
    partial void OnUiReady() { _=Verify(); }
    async Task Verify(){
        string result="ok";
        async Task Check(string js){
            for(int i=0;i<110;i++) {
                if(await web.CoreWebView2.ExecuteScriptAsync("!!("+js+")")=="true")return;
                await Task.Delay(90);
            }
            throw new Exception("Failed check "+js);
        }
        try{
            var c=web.CoreWebView2;
            if(!Text.StartsWith("XYZ-SSH "))throw new Exception("Unexpected host window title");
            await Check("document.title==='XYZ-SSH' && document.querySelector('.brand b').innerText==='XYZ-SSH' && typeof window.xyzClose==='function'");
            await Check("document.querySelectorAll('.entry').length===2 && document.querySelector('#home').offsetWidth && document.querySelector('#sidebar').hidden");
            if(Environment.GetEnvironmentVariable("HXY_TEST_RESTART")=="1"){
                await c.ExecuteScriptAsync("document.querySelector('.entry [title=编辑连接]').click()");
                await Check("document.querySelector('#rememberPassword').checked && !document.querySelector('#forgetPassword').hidden && !document.querySelector('#pw').value");
                using(var screenshot=File.Create(Path.Combine(Local,"saved-login.png")))await c.CapturePreviewAsync(CoreWebView2CapturePreviewImageFormat.Png,screenshot);
                await c.ExecuteScriptAsync("const userField=document.querySelector('#user');userField.value='different';userField.dispatchEvent(new Event('input'))");
                await Check("document.querySelector('#forgetPassword').hidden && !document.querySelector('#pw').placeholder.includes('已保存')");
                await c.ExecuteScriptAsync("document.querySelector('.modalhead button').click();document.querySelector('.entry [title=编辑连接]').click();document.querySelector('#pw').value='synthetic-rejected';document.querySelector('#go').click()");
                await Check("document.querySelector('#tabs .dot.exit')");
                await c.ExecuteScriptAsync("document.querySelector('#again').click()");
                await Check("!document.querySelector('#modal').open && document.querySelector('#tabs .dot.ready')");
                await c.ExecuteScriptAsync("document.querySelector('#rootTab').click();document.querySelectorAll('.entry .connect')[1].click()");
                await Check("document.querySelectorAll('#tabs .dot.ready').length===2");
                await c.ExecuteScriptAsync("document.querySelector('#rootTab').click();document.querySelector('.entry [title=编辑连接]').click();document.querySelector('#forgetPassword').click();");
                await Check("document.querySelector('#forgetPassword').hidden && !document.querySelector('#rememberPassword').checked");
                await c.ExecuteScriptAsync("document.querySelector('.modalhead button').click();document.querySelector('#manage').click();document.querySelector('#checkAll').click();document.querySelector('#deleteChecked').click();document.querySelector('#yes').click();");
                await Check("document.querySelectorAll('.entry').length===0");
                if(Profiles(config).Any()||pendingPasswords.Count!=0)throw new Exception("Stored profiles not removed");
                return;
            }
            await c.ExecuteScriptAsync("document.querySelector('.entry .connect').click()");
            await Check("document.querySelector('#autoAnalyze')?.checked");
            await c.ExecuteScriptAsync("document.querySelector('#pw').value="+JsonSerializer.Serialize(Environment.GetEnvironmentVariable("HXY_TEST_VALUE"))+";document.querySelector('#go').click();");
            await Check("document.querySelector('#fp')?.textContent==="+JsonSerializer.Serialize(Environment.GetEnvironmentVariable("HXY_TEST_PIN")));
            await c.ExecuteScriptAsync("document.querySelector('#accept').click()");
            await Check("document.querySelector('#analysisStatus').textContent.includes('ThinkPHP')");
            await Check("!document.querySelector('#audit').hidden");
            await Check("document.querySelector('#sidebar h3').innerText==='分析项目' && document.querySelector('.audit-tabs button:first-child').dataset.view==='overview' && document.querySelector('.audit-tabs').offsetTop<document.querySelector('.session-tools').offsetTop");
            await Check("document.querySelector('#audit').innerText.includes('local.test')");
            await Check("document.querySelector('.web-summary').innerText.includes('http://127.0.0.1:8090/')");
            await c.ExecuteScriptAsync("document.querySelector('#audit .primary').click()");
            await Check("document.querySelector('#audit').innerText.includes('HMAC')");
            using(var screenshot=File.Create(Path.Combine(Local,"native.png")))await c.CapturePreviewAsync(CoreWebView2CapturePreviewImageFormat.Png,screenshot);
            await c.ExecuteScriptAsync("document.querySelector('[data-view=db]').click()");
            await Check("document.querySelector('#audit').innerText.includes('orders')||document.querySelector('#audit').innerText.includes('order_items')");
            await Check("document.querySelectorAll('.table-scroll tbody tr').length===2 && !document.querySelector('.db-top .spinner')");
            await c.ExecuteScriptAsync("document.querySelector('.db-regex').click();const input=document.querySelector('.db-search-line input');input.value='^[234]$';input.dispatchEvent(new Event('input'));document.querySelector('.db-find').click()");
            await Check("document.querySelectorAll('.db-hit').length===2");
            await c.ExecuteScriptAsync("document.querySelector('.db-hit').click()");
            await Check("document.querySelector('.table-scroll td.found') && !document.querySelector('.db-top .spinner')");
            await c.ExecuteScriptAsync("document.querySelector('.export-table').click()");
            await Check("document.querySelector('.db-feedback')?.textContent.includes('已导出')");
            await c.ExecuteScriptAsync("const fmt=document.querySelector('.db-format');fmt.value='1';fmt.dispatchEvent(new Event('change'));document.querySelector('.export-matches').click()");
            await Check("document.querySelector('.db-feedback')?.textContent.includes('JSON')");
            using(var screenshot=File.Create(Path.Combine(Local,"database-native.png")))await c.CapturePreviewAsync(CoreWebView2CapturePreviewImageFormat.Png,screenshot);
            await c.ExecuteScriptAsync("document.querySelector('.add-rows').click();document.querySelector('.export').click();");
            await Check("document.querySelector('#excerptList')?.innerText.includes('2 条')");
            await c.ExecuteScriptAsync("document.querySelector('#reference').value='样本验证';document.querySelector('#saveReport').click()");
            await Check("!document.querySelector('#modal').open");
            await c.ExecuteScriptAsync("document.querySelector('#fileNav').click();");
            await Check("document.querySelectorAll('#table .file').length>=3");
            await Check("!document.querySelector('#terms').offsetHeight && !document.querySelector('#composer').offsetHeight && document.querySelector('#table').offsetHeight>220");
            await c.ExecuteScriptAsync("document.querySelector('#searchServer').click();document.querySelector('#searchMode').value='content';document.querySelector('#searchScope').value='/var/www/shop';document.querySelector('#remoteQuery').value='订单状态';document.querySelector('#runSearch').click();");
            await Check("document.querySelector('#fileRows .file-name')?.textContent.includes('notes.txt')");
            await c.ExecuteScriptAsync("document.querySelector('#fileRows .file-name').click()");
            await Check("document.querySelector('#fileText')?.value.includes('订单状态') && !document.querySelector('#fileText').readOnly");
            await c.ExecuteScriptAsync("document.querySelector('#fileText').value='临时草稿';document.querySelector('#fileText').dispatchEvent(new Event('input'));document.querySelector('[data-view=db]').click()");
            await Check("document.querySelectorAll('.table-scroll tbody tr').length===2");
            await c.ExecuteScriptAsync("document.querySelector('#searchServer').click()");
            await Check("document.querySelector('#fileText')?.value==='临时草稿'");
            await c.ExecuteScriptAsync("document.querySelector('#saveText').click();document.querySelector('#yes').click()");
            await Check("document.querySelector('#transfer').innerText.includes('已保存') && document.querySelector('#saveText').disabled");
            await c.ExecuteScriptAsync("document.querySelector('#closeDoc').click();document.querySelector('#fileNav').click()");
            await Check("document.querySelectorAll('#table .file').length>=3");
            await c.ExecuteScriptAsync("document.querySelector('#archives').click()");
            await Check("document.querySelectorAll('.history-item').length===2");
            await c.ExecuteScriptAsync("document.querySelector('.history-item').click()");
            await Check("document.querySelector('.offline-tab.chosen') && document.querySelector('#audit').innerText.includes('HMAC')");
            await c.ExecuteScriptAsync("document.querySelector('.offline-tab button').click()");
            await Check("!document.querySelector('.offline-tab') && document.querySelectorAll('#table .file').length>=3");
            await c.ExecuteScriptAsync("document.querySelector('#rootTab').click();document.querySelector('#manage').click();document.querySelector('#checkAll').click();document.querySelector('#connectChecked').click();");
            await Check("document.querySelector('#batchStep')?.innerText.includes('1 / 1') && document.querySelector('#label').value==='本地测试二' && !document.querySelector('#pw').value");
            await c.ExecuteScriptAsync("document.querySelector('#pw').value="+JsonSerializer.Serialize(Environment.GetEnvironmentVariable("HXY_TEST_SECOND"))+";document.querySelector('#go').click();");
            await Check("document.querySelector('#fp')?.textContent==="+JsonSerializer.Serialize(Environment.GetEnvironmentVariable("HXY_TEST_SECOND_PIN")));
            await c.ExecuteScriptAsync("document.querySelector('#accept').click()");
            await Check("document.querySelectorAll('.compare-grid th[scope=col]').length===2 && document.querySelector('.compare-grid').innerText.includes('test-server') && document.querySelector('.compare-grid').innerText.includes('second-server')");
            await Check("document.querySelector('.compare-scope').value==='selection' && document.querySelector('#saveState .archive-saved')");
            using(var screenshot=File.Create(Path.Combine(Local,"native-multi.png")))await c.CapturePreviewAsync(CoreWebView2CapturePreviewImageFormat.Png,screenshot);
            await c.ExecuteScriptAsync("document.querySelector('.compare-export').click()");
            await Check("document.querySelectorAll('#tabs .tab .dot.ready').length===2");
        }catch(Exception e){result=e.Message;}
        finally{
            File.WriteAllText(Path.Combine(Local,"native-result.txt"),result);
            quitting=true;Close();
        }
    }
}
#endif
