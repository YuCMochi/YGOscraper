import React from 'react';

const METHODS = [
    { id: 'store', label: '超商取貨' },
    { id: 'post', label: '郵寄' },
    { id: 'home', label: '宅配' },
];

/** 勾選可接受的取貨方式，至少要留一種 */
const ShippingMethodPicker = ({ value, onChange }) => (
    <div className="flex flex-wrap gap-x-4 gap-y-1">
        {METHODS.map(({ id, label }) => {
            const checked = value.includes(id);
            return (
                <label key={id} className="flex items-center gap-1.5 text-sm whitespace-nowrap">
                    <input
                        type="checkbox"
                        checked={checked}
                        disabled={checked && value.length === 1}
                        onChange={() => onChange(checked ? value.filter((m) => m !== id) : [...value, id])}
                    />
                    {label}
                </label>
            );
        })}
    </div>
);

export default ShippingMethodPicker;
