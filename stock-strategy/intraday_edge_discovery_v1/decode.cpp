// Fixed canonical collector JSONL. Reject unsupported layouts, never write raw messages.
#include <zlib.h>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <cmath>
#include <cassert>
static char line[65536];
char* field(const char* key) {
 auto p=strstr(line,key);
 if(!p) return nullptr;
 p+=strlen(key); while(*p==' '||*p=='"') ++p;
 return p;
}
int tmillis(char* p){
 if(!p||strlen(p)<8) return -999999;
 return ((atoi(p)-9)*3600+atoi(p+3)*60+atoi(p+6))*1000+(p[8]=='.'?atoi(p+9)%1000:0);
}
double num(char* p){return p?atof(p):0;}
double depth(char* p){
 double v=0;
 while(*p && *p!=']'){
 if(*p>='0'&&*p<='9')v+=strtod(p,&p);else ++p;
 }
 return v;
}
int main(int argc,char** argv){
 auto f=gzopen(argv[1],"rb"); assert(f);
 gzbuffer(f,1<<20);
 bool book=strstr(argv[1],"books");
 long n=0;
 while(gzgets(f,line,sizeof line)){
  ++n;
  auto s=field("\"stock_id\":");auto t=field("\"received_at\":");
  assert(s&&t&&strchr(line,'\n'));
  int ms=tmillis(t+11)+(strchr(t,'Z')&&strchr(t,'Z')<t+28?28800000:0);
  if(ms<0||ms>16200000)continue;
  int x[9]={atoi(s),ms};
  if(book){
   auto b=field("\"buy_prices\":["); auto a=field("\"sell_prices\":[");
   auto u=field("\"buy_volumes\":[");auto v=field("\"sell_volumes\":[");
   if(!a||!b||!u||!v||num(b)<=0||num(a)<num(b))continue;
   x[2]=round(100*num(b));x[3]=round(100*num(a));x[4]=depth(u);x[5]=depth(v);x[6]=num(u);x[7]=num(v);
  }else{
   x[2]=round(100*num(field("\"deal_price\":")));x[3]=num(field("\"deal_volume\":"));
   x[4]=round(100*num(field("\"buy_price\":")));x[5]=round(100*num(field("\"sell_price\":")));
   x[6]=num(field("\"in_out_flag\":"));x[7]=num(field("\"serial_no\":"));x[8]=tmillis(field("\"quote_time\":"));
   if(x[2]<=0||x[4]<=0||x[5]<x[4]||x[3]<0)continue;
  }
  assert(fwrite(x,4,book?8:9,stdout)==(book?8:9));
 }
 assert(gzeof(f)&&gzclose(f)==Z_OK);
 fprintf(stderr,"%ld",n);
}
