select
    l.loan_id,
    l.customer_id,
    l.branch_code,
    p.asset_class as product_class,
    l.balance,
    greatest(l.balance - coalesce(c.cover_value, 0), 0) as net_exposure,
    l.balance * p.risk_weight as risk_weighted_assets
from active_loans l
join products p using (product_code)
left join collateral_cover c on c.loan_id = l.loan_id
