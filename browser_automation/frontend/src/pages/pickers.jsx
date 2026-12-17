import { useState } from "react";
import { format, parseISO } from "date-fns";
import { CalendarDays } from "lucide-react";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Calendar } from "@/components/ui/calendar";

export const IndustrySelect = ({ options, value, onChange }) => (
  <div className="space-y-2">
    <span id="industry-label" className="field-label">Industry</span>
    <Select value={value} onValueChange={onChange}>
      <SelectTrigger aria-labelledby="industry-label" data-testid="select-industry" className="field-input h-auto">
        <SelectValue placeholder="Select industry…" />
      </SelectTrigger>
      <SelectContent className="border-white/10 bg-[#0F172A] text-slate-100">
        {options.map((o) => <SelectItem key={o} value={o} data-testid={`select-industry-option-${o.toLowerCase()}`}>{o}</SelectItem>)}
      </SelectContent>
    </Select>
  </div>
);

export const DatePicker = ({ value, onChange }) => {
  const [open, setOpen] = useState(false);
  const date = value ? parseISO(value) : undefined;
  return (
    <div className="space-y-2">
      <span id="kickoff-label" className="field-label">Project kickoff date</span>
      <Popover open={open} onOpenChange={setOpen}>
        <PopoverTrigger asChild>
          <button type="button" aria-labelledby="kickoff-label" data-testid="datepicker-kickoff" data-agent-kind="datepicker"
            className="field-input flex items-center justify-between text-left">
            <span className={date ? "text-slate-100" : "text-slate-600"}>{date ? format(date, "PPP") : "Pick a date"}</span>
            <CalendarDays className="h-4 w-4 text-slate-500" />
          </button>
        </PopoverTrigger>
        <PopoverContent data-testid="datepicker-kickoff-calendar" className="w-auto border-white/10 bg-[#0F172A] p-0 text-slate-100">
          <Calendar mode="single" selected={date} defaultMonth={date}
            onSelect={(d) => { onChange(d ? format(d, "yyyy-MM-dd") : ""); setOpen(false); }} />
        </PopoverContent>
      </Popover>
    </div>
  );
};
