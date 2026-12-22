package local.apartment.check;
import java.util.regex.*;
import java.time.*;
class Check {
 static String match(String text,String regex){
  Matcher m=Pattern.compile(regex).matcher(text.replaceAll("[\\s\\u00a0]+",""));
  return m.find()?m.group():"";
 }
 static String fee(String s){return match(s,"이번달관리비[0-9,]+원");}
 static String time(String s){return match(s,"잔여무료주차시간[0-9]+시간[0-9]+분");}
 static boolean parking(String text,int count){
  return count==3 && text.contains("방문차량예약") && text.contains("즐겨찾기") && text.contains("다음")
   && !text.contains("전월내역") && !text.contains("잔여무료주차시간");
 }
 static boolean aligned(int[][] r){
  for(int i=0;i<3;i++){
   int w=r[i][2]-r[i][0];
   if(w<100||r[i][3]<=r[i][1]||Math.abs(r[i][0]-r[0][0])>w/10||
      Math.abs(r[i][2]-r[0][2])>w/6||(i>0&&r[i][1]<=r[i-1][3]))return false;
  }
  return true;
 }
 static String plan(LocalDate day,boolean weekdays){
  StringBuilder b=new StringBuilder();
  for(int i=0;i<30;i++,day=day.plusDays(1))
   if(!weekdays||day.getDayOfWeek().getValue()<6)b.append(day).append(" ");
  return b.toString().trim();
 }
 public static void main(String[] args){
  assert fee("이번 달 관리비\n123,456원 확인").equals("이번달관리비123,456원");
  assert fee("지난 달 관리비 123원").isEmpty();
  assert time("잔여 무료 주차 시간 42시간 09분").endsWith("42시간09분");
  String screen="방문차량예약예약하기다음즐겨찾기";
  assert parking(screen,3);
  assert !parking(screen,2);
  assert !parking(screen+"전월내역",3);
  assert !parking("방문차량예약",3);
  int[][] boxes={{741,738,1801,800},{741,980,1801,1040},{741,1220,1761,1283}};
  assert aligned(boxes);
  boxes[2][1]=900;
  assert !aligned(boxes);
  LocalDate d=LocalDate.parse("2026-12-22");
  assert plan(d,true).split(" ").length==22;
  assert plan(d,false).endsWith("2027-01-20");
 }
}
