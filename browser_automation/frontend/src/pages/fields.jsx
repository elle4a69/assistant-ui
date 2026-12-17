export const Field = ({ id, label, testid, ...props }) => (
  <div className="space-y-2">
    <label htmlFor={id} className="field-label">{label}{props.required && <span className="text-pink-400"> *</span>}</label>
    <input id={id} name={id} data-testid={testid} className="field-input" {...props} />
  </div>
);

export const Choice = ({ label, testid, big, ...props }) => (
  <label className={`choice ${props.checked ? "choice-on" : ""} ${big ? "px-5 py-4" : "px-4 py-2.5"}`}>
    <input data-testid={testid} {...props} />
    <span className={big ? "font-display font-semibold" : "text-sm"}>{label}</span>
  </label>
);
