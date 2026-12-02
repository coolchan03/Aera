const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '../../app/static/js/fixed_assets.js'), 'utf8');
const plain = x => JSON.parse(JSON.stringify(x));
const deferred = () => { let resolve; const promise = new Promise(r => { resolve = r; }); return {promise, resolve}; };
const safe = x => String(x ?? '').replace(/[&<>"']/g, ch => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
const submit = {preventDefault(){}};
const reviewed = {
    run_date:'2026-06-01', posting_count:1, skipped_count:0, blocked_count:0, total_depreciation:'160.00', preview_token:'b'.repeat(64),
    assets:[{asset_number:'FA-0001',name:'<img onerror=evil()>',reason:'ready',carrying_value_before:'12000.00',carrying_value_after:'11840.00',proposed_depreciation:'160.00',warnings:['<script>bad</script>']}],
};
const disposedReview = {asset_number:'FA-1',name:'Equipment',cost:'12000.00',accumulated:'0.00',depreciation_due:'160.00',proposed_depreciation:'160.00',accumulated_at_disposal:'160.00',carrying_value_at_disposal:'11840.00',proceeds:'0.00',gain_loss:'-11840.00',warnings:[],preview_token:'c'.repeat(64)};

function harness() {
    const elements = new Map(), requests = [], downloads = [], notifications = [];
    const make = (id, extra={}) => {
        const el = {innerHTML:'', textContent:'', disabled:false, isConnected:true, ...extra};
        elements.set(id, el);
        return el;
    };
    const form = {run_date:{value:'2026-06-01'},disposal_date:{value:'2026-06-01'},proceeds:{value:'0.00'},deposit_account_id:{value:''},catch_up_depreciation:{checked:true},first_run_date:{value:'2026-06-01'},frequency:{value:'monthly'},periods:{value:'12'},reportValidity:()=>true};
    make('modal-overlay', {classList:{contains:()=>false}});
    let company='company-1', locked=false, onClose=()=>{};
    const api = {
        post: async (url,payload) => {
            requests.push({method:'POST',url,payload:plain(payload)});
            if (url.endsWith('/preview')) return url.includes('/dispose') ? disposedReview : reviewed;
            return {posted:1,skipped:0,total:160,gain_loss:-11840};
        },
        get: async url => {requests.push({method:'GET',url}); if (url.startsWith('/accounts')) return [{id:7,name:'Checking',is_active:true}];return {purchase_date:'2024-01-01',book_depreciable:true};},
    };
    const app = {_navSeq:1,_overtaken(n){return n!==this._navSeq;},isLocked:()=>locked,navigate(){this._navSeq++;},lockForms(){},hideWriteControls(){}};
    const context = {App:app, Store:{get:()=>company},API:api,escapeHtml:safe,accountLabel:a=>safe(a.name),formatCurrency:String,todayISO:()=> '2026-06-01',URLSearchParams,Blob,
        URL:{createObjectURL:()=> 'blob:example',revokeObjectURL(){}},setTimeout:fn=>fn(),
        document:{getElementById:id=>elements.get(id),createElement:()=>({click(){downloads.push(this.download);}})},
        openModal:(_title,_body,options)=>{onClose();onClose=options?.onClose||(()=>{});make('fa-book-review');make('fa-book-review-form',form);for(const id of ['fa-review-fields','fa-review-post','fa-review-preview','fa-review-result','fa-review-message','fa-projection-result','fa-projection-export']) make(id);elements.get('fa-review-post').disabled=true;},
        closeModal(){onClose();},toastPosted:x=>notifications.push(x),toast:x=>notifications.push(x)};
    const page = vm.runInNewContext(source+'\nFixedAssetsPage',context);
    return {page,api,app,form:()=>elements.get('fa-book-review-form'),elements,requests,downloads,notifications,setCompany:x=>company=x,setLocked:x=>locked=x};
}

test('depreciation requires a review and sends the exact reviewed payload and token', async()=>{
    const h=harness();h.page.showDepreciationForm();
    await h.page.postReviewed(submit);assert.equal(h.requests.length,0);
    await h.page.previewReview();assert.deepEqual(h.requests[0],{method:'POST',url:'/fixed-assets/run-depreciation/preview',payload:{run_date:'2026-06-01'}});
    assert.equal(h.elements.get('fa-review-post').disabled,false);
    const html=h.elements.get('fa-review-result').innerHTML;
    assert.match(html,/&lt;img onerror=evil\(\)&gt;/);assert.doesNotMatch(html,/<img|<script>/);
    await h.page.postReviewed(submit);assert.deepEqual(h.requests[1],{method:'POST',url:'/fixed-assets/run-depreciation',payload:{run_date:'2026-06-01',expected_preview_token:reviewed.preview_token}});
    assert.equal(h.notifications.length,1);
});

test('blocked and empty reviews cannot post even through direct submit', async()=>{
    for(const bad of [{blocked_count:1},{posting_count:0}]) {
        const h=harness();h.api.post=async()=>({...reviewed,...bad});h.page.showDepreciationForm();await h.page.previewReview();
        assert.equal(h.elements.get('fa-review-post').disabled,true);await h.page.postReviewed(submit);assert.equal(h.notifications.length,0);
    }
});

test('changing a reviewed input invalidates token and rejects late previews',async()=>{
    const h=harness();h.page.showDepreciationForm();await h.page.previewReview();
    h.form().run_date.value='2026-07-01';h.page.invalidateReview();await h.page.postReviewed(submit);
    assert.equal(h.requests.length,1);assert.equal(h.elements.get('fa-review-post').disabled,true);
    const wait=deferred();h.api.post=()=>wait.promise;const pending=h.page.previewReview();
    h.form().run_date.value='2026-08-01';h.page.invalidateReview();wait.resolve(reviewed);await pending;
    assert.equal(h.page.reviewState.preview,null);assert.match(h.elements.get('fa-review-result').innerHTML,/Inputs changed/);
});

test('company switches, navigation and read-only mode prevent posting',async()=>{
    for(const change of [h=>h.setCompany('company-2'),h=>h.app._navSeq++,h=>h.setLocked(true)]) {
        const h=harness();h.page.showDepreciationForm();await h.page.previewReview();change(h);await h.page.postReviewed(submit);assert.equal(h.requests.length,1);
    }
});

test('disposal preserves exact string proceeds, allows no deposit for zero, and posts only after review',async()=>{
    const h=harness();await h.page.showDisposeForm(31);await h.page.previewReview();
    const payload={disposal_date:'2026-06-01',proceeds:'0.00',deposit_account_id:null,catch_up_depreciation:true};
    assert.deepEqual(h.requests[2],{method:'POST',url:'/fixed-assets/31/dispose/preview',payload});
    assert.match(h.elements.get('fa-review-result').innerHTML,/-\$11840\.00/);
    h.form().proceeds.value='1234567890123.45';await h.page.postReviewed(submit);assert.equal(h.requests.length,3);
    h.form().proceeds.value='0.00';await h.page.postReviewed(submit);
    assert.deepEqual(h.requests[3],{method:'POST',url:'/fixed-assets/31/dispose',payload:{...payload,expected_preview_token:disposedReview.preview_token}});
});

test('posting conflicts invalidate the review and require another preview',async()=>{
    const h=harness();h.page.showDepreciationForm();await h.page.previewReview();h.api.post=async()=>{throw Error('Preview again');};
    await h.page.postReviewed(submit);assert.equal(h.page.reviewState.preview,null);
    assert.equal(h.elements.get('fa-review-post').disabled,true);assert.equal(h.elements.get('fa-review-message').textContent,'Preview again');
});

test('book history escapes journal evidence and offers source drill-down',()=>{
    const h=harness();const html=h.page.renderBookHistory({asset_id:8,asset_number:'FA-8',name:'<bad>',status:'registered',book_depreciable:true,purchase_date:'2024-01-01',placed_in_service_date:'2024-01-01',cost:'10.00',accumulated:'3.00',carrying_value_before_disposal_or_current:'7.00',linked_opening_depreciation:'0.00',linked_posted_depreciation:'3.00',unexplained_accumulated_difference:'0.00',warnings:['<script>'],annual:[{year:2024,opening_depreciation:'0.00',posted_depreciation:'3.00'}],journals:[{transaction_id:4,date:'2024-03-01',kind:'depreciation',description:'<img>',status:'linked',book_depreciation:'3.00'}]});
    assert.match(html,/#\/journal\/4/);assert.match(html,/showBookProjection\(8\)/);assert.match(html,/&lt;img&gt;/);assert.doesNotMatch(html,/<script>|<img>|<bad>/);
});

test('reconciliation keeps missing balances distinct from zero and escapes evidence',()=>{
    const h=harness();const html=h.page.renderBookReconciliation({note:'<note>',active_asset_count:2,register_cost:'30.00',register_accumulated_depreciation:'3.00',register_book_value:'27.00',status:'review',accounts:[{account_number:'1500',account_name:'<asset>',expected_debit_balance:'30.00',ledger_debit_balance:null,ledger_less_register:null,status:'review',types:[{asset_type:'<type>',role:'cost',expected_debit_balance:'30.00'}],warnings:['<warning>']}],unmapped:[]});
    assert.match(html,/Not available/);assert.match(html,/&lt;warning&gt;/);assert.doesNotMatch(html,/<asset>|<warning>|<note>/);
});

const forecast = {asset_number:'FA-8',name:'Equipment',convention:'<estimate>',opening_book_value:'100.00',projected_depreciation:'10.00',closing_book_value:'90.00',warnings:[],annual:[{year:2026,projected_depreciation:'10.00'}],runs:[{run_date:'2026-06-01',opening_book_value:'100.00',projected_depreciation:'10.00',accumulated_depreciation:'10.00',closing_book_value:'90.00'}]};
test('forecast is read-only, renders annual totals and exports only a current result',async()=>{
    const h=harness();h.page.showBookProjection(8);h.api.get=async url=>{h.requests.push({method:'GET',url});return forecast;};
    await h.page.loadBookProjection({...submit,target:h.form()});
    assert.deepEqual(h.requests,[{method:'GET',url:'/fixed-assets/8/book-projection?first_run_date=2026-06-01&frequency=monthly&periods=12'}]);
    assert.match(h.elements.get('fa-projection-result').innerHTML,/Annual forecast totals/);assert.match(h.elements.get('fa-projection-result').innerHTML,/&lt;estimate&gt;/);
    h.page.exportBookHistory();assert.deepEqual(h.downloads,['fixed-asset-8-book-forecast.json']);
    h.page.clearBookProjection();h.page.exportBookHistory();assert.equal(h.downloads.length,1);
});

test('forecast responses are discarded after input or company changes',async()=>{
    for(const change of [h=>{h.form().periods.value='4';h.page.clearBookProjection();},h=>h.setCompany('company-2')]) {
        const h=harness();h.page.showBookProjection(8);const wait=deferred();h.api.get=()=>wait.promise;
        const pending=h.page.loadBookProjection({...submit,target:h.form()});change(h);wait.resolve(forecast);await pending;
        assert.equal(h.elements.get('fa-projection-export').disabled,true);assert.equal(h.page.reviewState.history,null);
    }
});
