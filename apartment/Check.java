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
  LocalDate d=LocalDate.parse("2026-12-22");
  assert plan(d,true).split(" ").length==22;
  assert plan(d,false).endsWith("2027-01-20");
 }
}
