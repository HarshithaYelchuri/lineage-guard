with provisions_by_region as (
    select
        b.region,
        sum(p.provision_amt) as provisions
    from provisions p
    join loans_snapshot s on s.loan_id = p.loan_id
    join branches b on b.branch_code = s.branch_code
    group by b.region
)

select
    e.region,
    sum(e.balance) as balance,
    sum(e.risk_weighted_assets) as risk_weighted_assets,
    max(r.provisions) as provisions,
    sum(e.risk_weighted_assets) * 0.115 as capital_required
from branch_exposure e
left join provisions_by_region r on r.region = e.region
group by e.region
