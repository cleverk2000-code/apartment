package local.apartment.check;
import android.app.*;
import android.content.*;
import android.os.*;
import android.widget.*;
import android.view.*;
import java.time.*;
public class Main extends Activity {
 LinearLayout box;
 TextView result;
 LocalDate start=LocalDate.now();
 void button(String label,View.OnClickListener click){
  Button b=new Button(this);b.setText(label);b.setOnClickListener(click);box.addView(b);
 }
 TextView label(String s,int size){
  TextView v=new TextView(this);v.setText(s);v.setTextSize(size);v.setPadding(0,24,0,24);box.addView(v);return v;
 }
 EditText input(String hint){
  EditText e=new EditText(this);e.setHint(hint);e.setSingleLine();e.setSaveEnabled(false);e.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO);box.addView(e);return e;
 }
 public void onCreate(Bundle b){
  super.onCreate(b);getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
  ScrollView scroll=new ScrollView(this);box=new LinearLayout(this);box.setOrientation(LinearLayout.VERTICAL);
  box.setPadding(42,96,42,120);scroll.addView(box);setContentView(scroll);
  label("아파트 테스트  /  0.3",25);
  label("아파트아이에 먼저 로그인하세요. 3분 동안 공식 앱의 화면 문구를 읽습니다. 두 칸을 비우면 조회만 합니다. 입력하면 빈 예약 양식에 한 번 채웁니다. 날짜 선택과 제출은 직접 하세요.",16);
  button("접근성 설정 열기",v->startActivity(new Intent(android.provider.Settings.ACTION_ACCESSIBILITY_SETTINGS)));
  EditText car=input("차량번호 (선택)"),phone=input("휴대폰 번호 (선택)");
  phone.setInputType(android.text.InputType.TYPE_CLASS_PHONE);
  result=label("",16);
  button("3분 테스트 시작 · 아파트아이 열기",v->{
   if(Probe.instance==null){result.setText("접근성에서 아파트 테스트를 켜주세요.");return;}
   Intent app=getPackageManager().getLaunchIntentForPackage("aptip.app");
   if(app==null){result.setText("아파트아이 앱을 찾지 못했습니다.");return;}
   String c=car.getText().toString().replace(" ",""),p=phone.getText().toString().replaceAll("[- ]","");
   if(!(c.isEmpty()&&p.isEmpty())&&!(c.matches("[0-9]{2,3}[가-힣][0-9]{4}")&&p.matches("010[0-9]{8}"))){
    result.setText("두 칸을 비우거나 차량번호와 010 번호를 함께 입력하세요.");return;
   }
   Probe.plate=c;Probe.phone=p;car.setText("");phone.setText("");
   Probe.resetReport();
   long end=SystemClock.elapsedRealtime()+180000;Probe.until=end;
   new Handler(Looper.getMainLooper()).postDelayed(()->{if(Probe.until==end)Probe.stop();},180000);
   startActivity(app);
  });
  button("중지하고 결과 보기",v->{Probe.stop();refresh();});
  button("진단 복사 · 금액과 개인정보 제외",v->{android.content.ClipboardManager cm=getSystemService(android.content.ClipboardManager.class);cm.setPrimaryClip(ClipData.newPlainText("진단",Probe.diag()));Toast.makeText(this,"진단 복사 완료",Toast.LENGTH_SHORT).show();});
  button("결과 지우기",v->{Probe.stop();Probe.resetReport();refresh();});
  label("30일 일정 미리보기 · 예약 전송 없음",19);
  CheckBox week=new CheckBox(this);week.setText("월~금만 포함 (공휴일 포함)");box.addView(week);
  TextView dates=label("",15);
  Runnable render=()->dates.setText(Check.plan(start,week.isChecked()));
  week.setOnCheckedChangeListener((v,x)->render.run());
  button("시작일 선택",v->{
   DatePickerDialog d=new DatePickerDialog(this,(w,y,m,day)->{start=LocalDate.of(y,m+1,day);render.run();},start.getYear(),start.getMonthValue()-1,start.getDayOfMonth());
   d.getDatePicker().setMinDate(System.currentTimeMillis());d.show();
  });render.run();
 }
 void refresh(){result.setText((Probe.until>SystemClock.elapsedRealtime()?"감지 중":"중지됨")+"\n"+Probe.report());}
 public void onResume(){super.onResume();refresh();}
}
