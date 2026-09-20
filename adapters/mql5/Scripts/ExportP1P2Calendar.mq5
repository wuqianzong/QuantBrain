// Research-only calendar export. No trading operations or account data.
// Calendar times are SERVER WALL TIMES, deliberately not labelled UTC.
// Historical revisions are not a point-in-time news archive.
#property script_show_inputs
input datetime StartServerTime=D'2015.01.01 00:00:00';
input datetime EndServerTime=D'2026.09.17 00:00:00';

string NumberOrEmpty(long value)
{
   if(value==LONG_MIN) return "";
   return DoubleToString((double)value/1000000.0,6);
}

void OnStart()
{
   string currencies[]={"EUR","USD"};
   string suffix=IntegerToString((long)TimeGMT());
   string name="p1p2_calendar_"+suffix+".csv";
   int file=FileOpen(name,FILE_WRITE|FILE_CSV|FILE_ANSI,',',CP_UTF8);
   if(file==INVALID_HANDLE) { Print("File error: ",GetLastError()); return; }
   FileWrite(file,"retrieved_at_utc","currency","id","event_id","time_server",
      "period_server","revision","importance","event_name","actual","forecast",
      "previous","revised_previous");
   string retrieved=TimeToString(TimeGMT(),TIME_DATE|TIME_SECONDS);
   int written=0;
   for(int c=0;c<ArraySize(currencies);c++)
   {
      // Monthly chunks bound response size; errors remain explicit in Journal.
      datetime begin=StartServerTime;
      while(begin<EndServerTime && !IsStopped())
      {
         datetime finish=(datetime)MathMin((long)begin+28*86400,(long)EndServerTime);
         MqlCalendarValue values[];
         ResetLastError();
         int n=CalendarValueHistory(values,begin,finish,NULL,currencies[c]);
         if(n<0) Print("Calendar error: ",currencies[c]," ",TimeToString(begin)," ",GetLastError());
         for(int i=0;i<n;i++)
         {
            // Use half-open windows, even if provider includes the boundary.
            if(values[i].time<begin || values[i].time>=finish) continue;
            MqlCalendarEvent event;
            if(!CalendarEventById(values[i].event_id,event))
            { Print("Event metadata error: ",values[i].event_id); continue; }
            FileWrite(file,retrieved,currencies[c],values[i].id,values[i].event_id,
               TimeToString(values[i].time,TIME_DATE|TIME_SECONDS),
               TimeToString(values[i].period,TIME_DATE|TIME_SECONDS),values[i].revision,
               (int)event.importance,event.name,NumberOrEmpty(values[i].actual_value),
               NumberOrEmpty(values[i].forecast_value),NumberOrEmpty(values[i].prev_value),
               NumberOrEmpty(values[i].revised_prev_value));
            written++;
         }
         begin=finish;
      }
   }
   FileClose(file);
   Print("Research export rows: ",written,"; MQL5/Files/",name,
      ". Verify errors and historical server timezone before use.");
}
