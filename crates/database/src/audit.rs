//! Conservative, deterministic business-record checks. Unknown status codes
//! are never promoted to successful payments or reviews in progress.
use super::{Data, Database, Projection, Result, SHAPE, privacy};
use regex::Regex;
use std::{
    collections::{BTreeMap, HashMap},
    sync::LazyLock,
};

#[derive(Default, Clone)]
pub(super) struct Hint {
    meaning: Option<String>,
    codes: BTreeMap<String, State>,
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum State {
    Paid,
    Reviewing,
    Verifying,
    Other,
    Unknown,
}

fn state(label: &str) -> State {
    let lower = label.to_ascii_lowercase();
    match lower.as_str() {
        "审核中" | "審核中" | "审批中" | "審批中" | "under_review" | "under review"
        | "reviewing" | "in_review" | "in review" | "auditing" | "in_approval" => State::Reviewing,
        "认证中" | "認證中" => State::Verifying,
        "未认证" | "认证成功" | "认证失败" | "未認證" | "認證成功" | "認證失敗" | "未处理"
        | "取消" | "拒绝" | "已通过" | "通过" | "审核通过" | "approved" | "待审批"
        | "pending_review" => State::Other,
        _ => match payment(Some(&lower)) {
            Payment::Success => State::Paid,
            Payment::Other => State::Other,
            Payment::Unknown => State::Unknown,
        },
    }
}

fn parse_comment(comment: &str) -> Option<Hint> {
    if comment.is_empty() || comment.len() > 1024 {
        return None;
    }
    let raw = comment
        .trim()
        .replace(['：', '＝'], ":")
        .replace('，', ",")
        .replace('；', ";");
    let (label, codes) = match raw.split_once(':') {
        Some((label, codes)) if !label.trim().starts_with(|c: char| c.is_ascii_digit()) => {
            (label.trim(), codes)
        }
        _ if raw.starts_with(|c: char| c.is_ascii_digit()) => ("", raw.as_str()),
        _ => (raw.as_str(), ""),
    };
    let key = privacy::normalized(label).replace('_', "");
    let meaning = match key.as_str() {
        "用户id" | "会员id" | "用戶id" | "會員id" | "用户编号" | "会员编号" | "userid"
        | "申请人姓名" | "姓名" | "真实姓名" | "业务姓名" | "提现状态" | "提現狀態"
        | "审核状态" | "审批状态" | "審核狀態" | "審批狀態" => Some(key.clone()),
        _ if amount_field(std::slice::from_ref(&key)).is_some() => Some(key.clone()),
        _ => None,
    };
    let mut hint = Hint {
        meaning,
        ..Default::default()
    };
    if !codes.is_empty()
        && (label.is_empty()
            || label.contains("状态")
            || label.contains("狀態")
            || key.ends_with("status")
            || key.ends_with("state"))
    {
        static CODE: LazyLock<Regex> =
            LazyLock::new(|| Regex::new(r"([0-9]{1,6})\s*[-:=.]?\s*([\p{Han}a-zA-Z_]+)").unwrap());
        let mut last = 0;
        let separator = |c: char| c.is_whitespace() || matches!(c, ',' | ';' | '、' | '|' | '。');
        for entry in CODE.captures_iter(codes) {
            let matched = entry.get(0)?;
            if !codes[last..matched.start()].chars().all(separator)
                || hint
                    .codes
                    .insert(entry[1].to_string(), state(&entry[2]))
                    .is_some()
            {
                return None;
            }
            last = matched.end();
        }
        if !codes[last..].chars().all(separator) {
            return None;
        }
    }
    (hint.meaning.is_some() || !hint.codes.is_empty()).then_some(hint)
}

fn record_state(data: &Data, row: usize, column: usize) -> State {
    let Some(raw) = value(data, row, column) else {
        return State::Unknown;
    };
    classify(data.hints.get(&column), raw)
}

fn classify(hint: Option<&Hint>, raw: &str) -> State {
    hint.and_then(|hint| hint.codes.get(raw))
        .copied()
        .unwrap_or_else(|| state(raw))
}

pub(crate) struct ReviewGate {
    pub(crate) person: usize,
    pub(crate) status: usize,
    hint: Option<Hint>,
}
impl ReviewGate {
    pub(crate) fn matches(&self, raw: Option<&str>) -> bool {
        raw.is_some_and(|s| {
            matches!(
                classify(self.hint.as_ref(), s.trim()),
                State::Reviewing | State::Verifying
            )
        })
    }
}

fn mapped(data: &Data, column: usize, code: State, label: &str, out: &mut Vec<String>) {
    let Some(hint) = data.hints.get(&column) else {
        return;
    };
    let values = hint
        .codes
        .iter()
        .filter(|(_, v)| **v == code)
        .map(|(s, _)| s.as_str())
        .collect::<Vec<_>>();
    if !values.is_empty() {
        out.push(format!(
            "字段注释将「{}」中的 {} 标为{label}。",
            data.columns[column],
            values.join("、")
        ));
    }
}

impl Database {
    pub(super) fn annotate(&mut self, table: &str, column: &str, comment: &str) {
        if let Some(data) = self.tables.get_mut(table)
            && let Some(index) = data.columns.iter().position(|c| c == column)
            && let Some(hint) = parse_comment(comment)
        {
            data.hints.insert(index, hint);
        }
    }

    /// Audit a single snapshot, using the same projected cells as search/export.
    /// Row numbers are one-based and always refer to the original snapshot.
    pub fn audit(&self, table: &str) -> Vec<String> {
        let Some(data) = self.tables.get(table) else {
            return Vec::new();
        };
        let (payout, review, fields) = roles(table, data);
        let mut out = Vec::new();
        if !payout && !review {
            return out;
        }
        if payout {
            withdrawals(data, &fields, &mut out);
        }
        if review {
            reviews(data, &fields, &mut out);
        }
        if self.notes.iter().any(|s| s.contains("结果不完整")) {
            out.push("当前快照有截断，以上结果只覆盖已读取的记录。".into());
        }
        out
    }

    /// Restrict a freshly initialized schema before *any* physical row has
    /// been decoded. Source indices continue to point at the original layout.
    pub(super) fn business_projection(
        &mut self,
        proj: &mut Projection,
    ) -> Result<Option<ReviewGate>> {
        let data = self.tables.get_mut(&proj.table).ok_or(SHAPE)?;
        if !data.offsets.is_empty() || data.columns.len() != proj.indices.len() {
            return Err(SHAPE.into());
        }
        let (payout, review, fields) = roles(&proj.table, data);
        if !payout && !review {
            return Err("没有识别到明确的提现或审核业务字段。".into());
        }
        let mut include = Vec::new();
        if payout {
            let chosen = payout_fields(&fields)?;
            include.extend([chosen.paid, chosen.user, chosen.amount]);
            include.extend(chosen.currency);
        }
        let mut gate = None;
        if review {
            let (status, name) = review_fields(&fields);
            let status = status.ok_or("审核表无法唯一确定审核状态字段，请核对字段映射。")?;
            include.push(status);
            if let Some(person) = name {
                include.push(person);
                gate = Some(ReviewGate {
                    person: proj.indices[person],
                    status: proj.indices[status],
                    hint: data.hints.get(&status).cloned(),
                });
            }
        }
        include.sort_unstable();
        include.dedup();
        data.columns = include.iter().map(|&i| data.columns[i].clone()).collect();
        data.hints = include
            .iter()
            .enumerate()
            .filter_map(|(j, &i)| data.hints.remove(&i).map(|h| (j, h)))
            .collect();
        proj.indices = include.iter().map(|&i| proj.indices[i]).collect();
        Ok(gate)
    }
}

const REVIEW_STATUS: &[&str] = &[
    "auditstatus",
    "auditstate",
    "reviewstatus",
    "reviewstate",
    "approvalstatus",
    "审核状态",
    "审批状态",
    "審核狀態",
    "審批狀態",
];

fn roles(table: &str, data: &Data) -> (bool, bool, Vec<String>) {
    let name = privacy::normalized(table);
    let words: Vec<_> = name.split('_').collect();
    if words.iter().any(|s| {
        matches!(
            *s,
            "admin" | "admins" | "administrator" | "auth" | "authn" | "authz" | "grants"
        )
    }) || name.contains("管理员")
        || name.contains("管理員")
    {
        return (false, false, vec![]);
    }
    let payout = words.iter().any(|s| {
        matches!(
            *s,
            "withdraw"
                | "withdrawal"
                | "withdrawals"
                | "withdraws"
                | "cashout"
                | "cashouts"
                | "tixian"
        )
    }) || name.contains("cash_out")
        || ["提现", "提現", "取现", "取現"]
            .iter()
            .any(|s| name.contains(s));
    let review = words.iter().any(|s| {
        matches!(
            *s,
            "audit" | "audits" | "review" | "reviews" | "approval" | "approvals" | "shenhe"
        )
    }) || ["审核", "審核", "审批", "審批"]
        .iter()
        .any(|s| name.contains(s));
    let fields: Vec<_> = data
        .columns
        .iter()
        .enumerate()
        .map(|(i, n)| {
            data.hints
                .get(&i)
                .and_then(|h| h.meaning.clone())
                .unwrap_or_else(|| privacy::normalized(n).replace('_', ""))
        })
        .collect();
    let review = review || fields.iter().any(|v| REVIEW_STATUS.contains(&v.as_str()));
    (payout, review, fields)
}

// Match only explicit names. More specific alternatives precede generic ones.
// Competing matches of the same rank require manual review.
fn field(columns: &[String], names: &[&str]) -> Option<usize> {
    let mut found = columns
        .iter()
        .enumerate()
        .filter(|(_, v)| names.contains(&v.as_str()));
    let (index, _) = found.next()?;
    found.next().is_none().then_some(index)
}

fn status(columns: &[String], names: &[&str]) -> Option<usize> {
    if columns.iter().any(|v| names.contains(&v.as_str())) {
        field(columns, names)
    } else {
        field(
            columns,
            &["status", "state", "result", "状态", "狀態", "结果", "結果"],
        )
    }
}

fn value(t: &Data, row: usize, index: usize) -> Option<&str> {
    t.row(row).nth(index).flatten().map(str::trim).filter(|s| {
        !s.is_empty()
            && s.len() <= 192
            && !s.chars().any(char::is_control)
            && !matches!(*s, "已遮蔽" | "未存储" | "压缩或外部字段" | "NULL")
            && !s.starts_with("长文本 ·")
            && !s.starts_with("二进制 ·")
    })
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum Unit {
    Fen,
    Yuan,
    Unspecified,
}

fn amount_field(columns: &[String]) -> Option<(usize, Unit)> {
    const ACTUAL: &[&str] = &[
        "actualamount",
        "actualmoney",
        "actualreceived",
        "actualreceivedamount",
        "receivedamount",
        "actualpayout",
        "actualpayoutamount",
        "realamount",
        "realmoney",
        "netamount",
        "netpayout",
        "netreceived",
        "netwithdrawalamount",
        "actualwithdrawamount",
        "actualwithdrawalamount",
        "amountreceived",
        "creditedamount",
        "arrivalamount",
        "arrivalmoney",
        "arrivedamount",
        "到账金额",
        "实到金额",
        "实际到账金额",
        "实际到账",
        "到账数额",
        "实收金额",
        "实际收款金额",
        "到賬金額",
        "實際到賬金額",
        "到帳金額",
        "實際到帳金額",
        "實收金額",
    ];
    let mut matches = columns.iter().enumerate().filter_map(|(i, v)| {
        let (base, unit) = ["cents", "cent", "fen", "分"]
            .iter()
            .find_map(|s| v.strip_suffix(s))
            .map(|base| (base, Unit::Fen))
            .or_else(|| {
                ["yuan", "cny", "rmb", "元"]
                    .iter()
                    .find_map(|s| v.strip_suffix(s))
                    .map(|base| (base, Unit::Yuan))
            })
            .unwrap_or((v.as_str(), Unit::Unspecified));
        ACTUAL.contains(&base).then_some((i, unit))
    });
    let matched = matches.next()?;
    matches.next().is_none().then_some(matched)
}

// Parse a non-negative fixed-point decimal exactly; reject non-zero sub-fen
// precision, exponent notation, other currencies, and integer overflow.
fn fen(raw: &str, unit: Unit) -> Option<i128> {
    let raw = raw.strip_prefix('+').unwrap_or(raw);
    let (whole, frac) = if let Some((a, b)) = raw.split_once('.') {
        if b.is_empty() || !b.bytes().all(|v| v.is_ascii_digit()) {
            return None;
        }
        (a, b.trim_end_matches('0'))
    } else {
        (raw, "")
    };
    if whole.is_empty() || !whole.bytes().all(|v| v.is_ascii_digit()) {
        return None;
    }
    let n = whole.parse::<i128>().ok()?;
    if unit == Unit::Fen {
        return frac.is_empty().then_some(n);
    }
    let cents = match frac.as_bytes() {
        [] => 0,
        [a] => i128::from(a - b'0') * 10,
        [a, b] => i128::from(a - b'0') * 10 + i128::from(b - b'0'),
        _ => return None,
    };
    n.checked_mul(100)?.checked_add(cents)
}

enum Payment {
    Success,
    Other,
    Unknown,
}
fn payment(raw: Option<&str>) -> Payment {
    match raw.unwrap_or("").to_ascii_lowercase().as_str() {
        "success" | "successful" | "succeeded" | "paid" | "paid_out" | "settled" | "completed"
        | "成功" | "提现成功" | "提現成功" | "到账成功" | "支付成功" | "打款成功" | "已到账"
        | "已打款" | "已提现" | "已到帳" | "已到賬" | "已提現" => Payment::Success,
        "failed" | "failure" | "canceled" | "cancelled" | "rejected" | "declined" | "pending"
        | "processing" | "under_review" | "reviewing" | "refunded" | "reversed" | "失败"
        | "提现失败" | "已拒绝" | "已驳回" | "已取消" | "已退款" | "待审核" | "审核中"
        | "处理中" | "待打款" | "审核失败" | "已撤销" => Payment::Other,
        _ => Payment::Unknown,
    }
}

struct PayoutFields {
    paid: usize,
    user: usize,
    amount: usize,
    declared: Unit,
    currency: Option<usize>,
}
fn payout_fields(fields: &[String]) -> Result<PayoutFields> {
    let paid = status(
        fields,
        &[
            "withdrawstatus",
            "withdrawalstatus",
            "payoutstatus",
            "paymentstatus",
            "transferstatus",
            "提现状态",
            "提現狀態",
            "到账状态",
            "打款状态",
            "支付状态",
        ],
    );
    let user = field(
        fields,
        &[
            "userid",
            "uid",
            "memberid",
            "customerid",
            "用户id",
            "用户编号",
            "会员id",
            "会员编号",
            "用戶id",
            "會員id",
        ],
    );
    let amount = amount_field(fields);
    let currency_names = [
        "currency",
        "currencycode",
        "币种",
        "货币",
        "货币代码",
        "幣種",
        "貨幣",
    ];
    let currency = field(fields, &currency_names);
    if currency.is_none() && fields.iter().any(|v| currency_names.contains(&v.as_str())) {
        return Err("提现表存在多个币种字段，需先核对币种，未合计。".into());
    }
    let (Some(paid), Some(user), Some((amount, declared))) = (paid, user, amount) else {
        let mut missing = Vec::new();
        if paid.is_none() {
            missing.push("成功状态");
        }
        if user.is_none() {
            missing.push("用户 ID");
        }
        if amount.is_none() {
            missing.push("实际到账金额及单位");
        }
        return Err(format!(
            "提现表无法唯一确定{}，请核对字段映射。未使用申请金额或手续费替代实际到账金额。",
            missing.join("、")
        ));
    };
    Ok(PayoutFields {
        paid,
        user,
        amount,
        declared,
        currency,
    })
}
fn withdrawals(t: &Data, fields: &[String], out: &mut Vec<String>) {
    let PayoutFields {
        paid,
        user,
        amount,
        declared,
        currency,
    } = match payout_fields(fields) {
        Ok(v) => v,
        Err(message) => {
            out.push(message);
            return;
        }
    };
    out.push(format!(
        "提现核对按「{}」判断成功，按「{}」分组，累计「{}」。",
        t.columns[paid], t.columns[user], t.columns[amount]
    ));
    mapped(t, paid, State::Paid, "提现成功", out);
    let mut unknown = 0;
    let mut successful = 0;
    let mut decimal = false;
    let mut sample = None;
    for i in 0..t.len() {
        match record_state(t, i, paid) {
            State::Paid => {
                successful += 1;
                if declared == Unit::Unspecified
                    && value(t, i, amount)
                        .is_some_and(|s| s.contains('.') && fen(s, Unit::Yuan).is_some())
                {
                    decimal = true;
                }
            }
            State::Unknown => {
                unknown += 1;
                sample.get_or_insert(i + 1);
            }
            State::Other | State::Reviewing | State::Verifying => (),
        }
    }
    if let Some(row) = sample {
        out.push(format!("有 {unknown} 条状态无法确认，首条在第 {row} 行。请核对状态码映射，未将这些记录计为成功。"));
    }
    if successful == 0 {
        out.push("当前快照没有可确认的提现成功记录，未合计。".into());
        return;
    }
    let unit = match declared {
        Unit::Unspecified if decimal => {
            out.push("金额字段未标单位，含小数，以下按元试算，请核对单位。".into());
            Unit::Yuan
        }
        Unit::Unspecified => {
            out.push("金额字段未标单位，仅见整数，以下按分试算，请核对单位。".into());
            Unit::Fen
        }
        other => other,
    };
    let mut totals = HashMap::<&str, i128>::new();
    let mut sum = 0i128;
    let mut counted = 0;
    let mut skipped = None;
    for i in 0..t.len() {
        if record_state(t, i, paid) != State::Paid {
            continue;
        }
        let is_yuan = currency.is_none_or(|c| {
            value(t, i, c).is_some_and(|s| {
                matches!(
                    s.to_ascii_uppercase().as_str(),
                    "CNY" | "RMB" | "人民币" | "人民幣" | "元" | "￥" | "¥"
                )
            })
        });
        let record = value(t, i, user)
            .zip(value(t, i, amount).and_then(|s| fen(s, unit)))
            .filter(|_| is_yuan);
        let Some((id, money)) = record else {
            skipped.get_or_insert(i + 1);
            continue;
        };
        let Some(next) = sum.checked_add(money) else {
            out.push("合计超出精确计算范围，未返回统计结果。".into());
            return;
        };
        sum = next;
        *totals.entry(id).or_default() += money;
        if totals.len() > 500_000 {
            out.push("用户数超出本机核对上限，未返回统计结果。".into());
            return;
        }
        counted += 1;
    }
    if let Some(row) = skipped {
        out.push(format!(
            "已排除 {} 条用户 ID、金额或币种无法确认的成功记录，首条在第 {row} 行。",
            successful - counted
        ));
    }
    if counted == 0 {
        out.push("没有同时满足用户 ID、实际到账金额和币种要求的记录，未合计。".into());
        return;
    }
    let reached = totals.values().filter(|v| **v >= 100_000).count();
    out.push(format!("可核对的成功提现共 {counted} 笔，实际到账合计 {}.{:02} 元。按用户累计后，{} 人中有 {reached} 人达到或超过 1000 元。",sum/100,sum%100,totals.len()));
}

fn review_fields(fields: &[String]) -> (Option<usize>, Option<usize>) {
    let state = status(fields, REVIEW_STATUS);
    const PERSON: &[&str] = &[
        "realname",
        "truename",
        "fullname",
        "applicantname",
        "姓名",
        "真实姓名",
        "申请人姓名",
        "业务姓名",
        "真實姓名",
        "申請人姓名",
    ];
    let name = if fields.iter().any(|v| PERSON.contains(&v.as_str())) {
        field(fields, PERSON)
    } else {
        field(fields, &["name"])
    };
    (state, name)
}

fn reviews(t: &Data, fields: &[String], out: &mut Vec<String>) {
    let (state, name) = review_fields(fields);
    let Some(state) = state else {
        out.push("审核表无法唯一确定审核状态字段，请核对字段映射。".into());
        return;
    };
    mapped(t, state, State::Reviewing, "审核中", out);
    mapped(t, state, State::Verifying, "认证中", out);
    let mut rows = Vec::new();
    let mut count = 0;
    let mut verifying = 0;
    let mut unknown = 0;
    for i in 0..t.len() {
        match record_state(t, i, state) {
            current @ (State::Reviewing | State::Verifying) => {
                let suffix = if current == State::Reviewing {
                    count += 1;
                    ""
                } else {
                    verifying += 1;
                    "（认证中）"
                };
                if rows.len() < 50 {
                    let label = name.and_then(|n| value(t, i, n)).filter(|s| {
                        s.chars().count() <= 64
                            && s.chars().all(|c| {
                                c.is_alphabetic() || matches!(c, ' ' | '-' | '\'' | '·' | '・')
                            })
                    });
                    rows.push(match label {
                        Some(label) => format!("第 {} 行　{label}{suffix}", i + 1),
                        None => format!("第 {} 行　未确认业务姓名{suffix}", i + 1),
                    });
                }
            }
            State::Other | State::Paid => (),
            State::Unknown => unknown += 1,
        }
    }
    if count == 0 && verifying == 0 && unknown > 0 {
        out.push(format!(
            "「{}」中尚无可确认的审核中记录。",
            t.columns[state]
        ));
    } else if verifying == 0 || count > 0 {
        out.push(format!(
            "「{}」中明确标记为审核中的记录有 {count} 条。",
            t.columns[state]
        ));
    }
    if verifying > 0 {
        out.push(format!("「{}」标记为认证中的记录有 {verifying} 条。请核对审核列表是否将此状态显示为「审核中」。",t.columns[state]));
    }
    if count + verifying > rows.len() {
        out.push("仅列前 50 条。".into());
    }
    if unknown > 0 {
        out.push(format!("有 {unknown} 条状态无法确认，请核对状态码映射。"));
    }
    if name.is_none() && count + verifying > 0 {
        out.push("未匹配到唯一的业务姓名字段，请按行号复核。".into());
    }
    out.extend(rows);
}
