select
    b.region,
    b.branch_name,
    sum(e.balance) as balance,
    sum(e.risk_weighted_assets) as risk_weighted_assets
from loan_exposure e
join branches b on b.branch_code = e.branch_code
group by b.region, b.branch_name
