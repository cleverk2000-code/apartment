package local.apartment.check;
import android.accessibilityservice.AccessibilityService;
import android.view.accessibility.*;
import android.os.*;
import java.util.*;
public class Probe extends AccessibilityService {
 static Probe instance;
 static long until;
 static String plate="", phone="", fee="", time="", state="";
 static boolean list, form, calendar, filled;
 static void stop(){until=0;plate=phone="";}
 static int maxFields,scans;
 static boolean carSeen,phoneSeen,both,web;
 static final Set<String> labels=new LinkedHashSet<>();
 static void resetReport(){
  fee=time=state="";list=form=calendar=filled=carSeen=phoneSeen=both=web=false;
  maxFields=scans=0; labels.clear();
 }
 static String diag(){
  return "v0.3 · 스캔 "+scans+" · 웹뷰 "+web+"\n목록 "+list+" · 양식 "+form+" · 달력 "+calendar+
   "\n입력칸 최대 "+maxFields+" · 차량 형식 "+carSeen+" · 전화 형식 "+phoneSeen+
   "\n두 값 동시 확인 "+both+"\n자동입력 "+(filled?"시도":"미시도")+" · "+(state.isEmpty()?"양식 미확인":state)+"\n감지 문구 "+labels;
 }
 static String report(){
  return "관리비 "+(fee.isEmpty()?"미감지":fee)+"\n주차 "+(time.isEmpty()?"미감지":time)+"\n"+diag();
 }
 final Handler h=new Handler(Looper.getMainLooper());
 final Runnable tick=new Runnable(){
  public void run(){
   if(SystemClock.elapsedRealtime()>=until){stop();return;}
   scan();h.postDelayed(this,650);
  }
 };
 protected void onServiceConnected(){instance=this;}
 public void onInterrupt(){stop();}
 public void onDestroy(){h.removeCallbacks(tick);stop();instance=null;super.onDestroy();}
 int count;
 void walk(AccessibilityNodeInfo n,StringBuilder b,List<AccessibilityNodeInfo> fields,int depth){
  if(n==null||n.isPassword()||depth>45||++count>900)return;
  if(n.isVisibleToUser()){
   web|="android.webkit.WebView".equals(String.valueOf(n.getClassName()));
   if(n.getContentDescription()!=null)b.append(n.getContentDescription()).append(' ');
   if(n.getHintText()!=null)b.append(n.getHintText()).append(' ');
   if(n.isEditable()||"android.widget.EditText".equals(String.valueOf(n.getClassName())))fields.add(n);
   else if(n.getText()!=null)b.append(n.getText()).append(' ');
  }
  for(int i=0;i<n.getChildCount()&&count<900;i++)walk(n.getChild(i),b,fields,depth+1);
 }
 boolean set(AccessibilityNodeInfo n,String s){
  Bundle data=new Bundle();
  data.putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE,s);
  return n.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT,data);
 }
 public void onAccessibilityEvent(AccessibilityEvent e){
  if(SystemClock.elapsedRealtime()>=until){stop();return;}
  if(!h.hasMessages(0))h.post(tick);
 }
 void scan(){
  AccessibilityNodeInfo root=getRootInActiveWindow();
  if(root==null||!"aptip.app".contentEquals(String.valueOf(root.getPackageName())))return;
  count=0;
  StringBuilder b=new StringBuilder();
  ArrayList<AccessibilityNodeInfo> fields=new ArrayList<>();
  walk(root,b,fields,0);
  String s=b.toString().replaceAll("[\\s\\u00a0]+","");
  String f=Check.fee(s),t=Check.time(s);
  if(!f.isEmpty())fee=f;
  if(!t.isEmpty())time=t;
  scans++;
  s=s.replaceAll("[^가-힣0-9]","");
  for(String k:new String[]{"방문차량","예약하기","전월내역","무료주차","차량번호","휴대폰","방문일","즐겨찾기","다음","확인","닫기"})
   if(s.contains(k))labels.add(k);
  list|=!t.isEmpty()||s.contains("무료주차시간")||(s.contains("전월내역")&&s.contains("예약하기"));
  boolean cal=s.contains("방문일을선택해주세요")&&s.contains("확인")&&s.contains("닫기");
  calendar|=cal;
  maxFields=Math.max(maxFields,fields.size());
  boolean context=s.contains("방문일")||s.contains("방문차량")||(s.contains("차량번호")&&s.contains("휴대폰")&&s.contains("즐겨찾기"));
  boolean triple=Check.parking(s,fields.size());
  boolean target=triple||context&&((s.contains("차량번호")&&s.contains("휴대폰"))||fields.size()>=2||s.contains("방문차량을예약해주세요"));
  if(!target)return;
  form=true;
  AccessibilityNodeInfo a=null,p=null;
  boolean c=false,d=false;
  for(AccessibilityNodeInfo n:fields){
   String z=(String.valueOf(n.getHintText())+" "+n.getContentDescription()).replaceAll("\\s+","");
   if(z.contains("12가")||z.contains("차량번호"))a=n;
   if(z.contains("숫자만")||z.contains("휴대폰"))p=n;
   if(!n.isShowingHintText()&&n.getText()!=null){
    String v=n.getText().toString().replaceAll("[- ]","");
    c|=v.matches("[0-9]{2,3}[가-힣][0-9]{4}");
    d|=v.matches("010[0-9]{8}");
   }
  }
  carSeen|=c;phoneSeen|=d;both|=c&&d;
  if(filled||cal)return;
  if(plate.isEmpty()){state="조회 전용";return;}
  if(triple){
   int[][] boxes=new int[3][4];
   for(int i=0;i<3;i++){
    AccessibilityNodeInfo n=fields.get(i);
    android.graphics.Rect r=new android.graphics.Rect();
    n.getBoundsInScreen(r);
    boxes[i]=new int[]{r.left,r.top,r.right,r.bottom};
    if(!"android.widget.EditText".equals(String.valueOf(n.getClassName()))||!n.isEnabled()){
     state="입력칸 속성 불일치";return;
    }
   }
   if(!Check.aligned(boxes)||(a!=null&&a!=fields.get(0))||(p!=null&&p!=fields.get(1))){
    state="입력칸 배치 불일치";return;
   }
   a=fields.get(0);p=fields.get(1);
  }else if(fields.size()!=2){state="입력칸 "+fields.size()+"개";return;}
  if(a==null||p==null||a==p){state="입력칸 구분 불가";return;}
  if(!a.isEnabled()||!p.isEnabled()||!empty(a)||!empty(p)){state="기존 값 또는 비활성";return;}
  filled=true;
  boolean x=set(a,plate),y=x&&set(p,phone);
  plate=phone="";
  state=x&&y?"입력 요청 수락 · 화면 확인 필요":"입력 일부 또는 전체 실패";
 }
 static boolean empty(AccessibilityNodeInfo n){
  return n.isShowingHintText()||n.getText()==null||n.getText().length()==0;
 }
}
