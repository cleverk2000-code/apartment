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
 static String report(){
  return "관리비 "+(fee.isEmpty()?"미감지":fee)+"\n주차 "+(time.isEmpty()?"미감지":time)
   +"\n목록 "+list+" · 양식 "+form+" · 달력 "+calendar+"\n입력 시도 "+filled+" · "+state;
 }
 protected void onServiceConnected(){instance=this;}
 public void onInterrupt(){stop();}
 public void onDestroy(){stop();instance=null;super.onDestroy();}
 int count;
 void walk(AccessibilityNodeInfo n,StringBuilder b,List<AccessibilityNodeInfo> fields,int depth){
  if(n==null||n.isPassword()||depth>45||++count>900)return;
  if(n.isVisibleToUser()){
   if(n.isEditable()){fields.add(n);return;}
   CharSequence s=n.getText();
   if(s==null)s=n.getContentDescription();
   if(s!=null)b.append(s).append(' ');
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
  list|=s.contains("잔여무료주차시간");
  calendar|=s.contains("방문일을선택해주세요")&&s.contains("확인")&&s.contains("닫기");
  boolean target=s.contains("방문차량예약")&&s.contains("차량번호")&&s.contains("휴대폰번호")&&s.contains("방문일")&&s.contains("다음");
  if(!target)return;
  form=true;
  if(filled)return;
  state="입력칸 "+fields.size()+"개";
  if(plate.isEmpty()||fields.size()!=2)return;
  AccessibilityNodeInfo a=fields.get(0),p=fields.get(1);
  if(!(String.valueOf(a.getHintText()).contains("12가")&&String.valueOf(p.getHintText()).contains("숫자")))return;
  if((a.getText()!=null&&!a.isShowingHintText()&&a.getText().length()>0)||(p.getText()!=null&&!p.isShowingHintText()&&p.getText().length()>0))return;
  filled=true;
  boolean x=set(a,plate),y=x&&set(p,phone);
  plate=phone="";
  state=x&&y?"입력 요청 수락 · 화면 확인 필요":"입력 일부 또는 전체 실패";
 }
}
