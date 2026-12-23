use xyz_database::Database;

fn audit(table: &str, csv: &str) -> String {
    let db = Database::open(&format!("{table}.csv"), csv.as_bytes().to_vec()).unwrap();
    db.audit(table).join("\n")
}

#[test]
fn sums_net_fen_before_threshold_per_user() {
    let output = audit(
        "shop_withdrawals",
        concat!(
            "user_id,amount,actual_amount_cents,status,password\n",
            "1,90000,60001,success,excluded-marker\n",
            "1,80000,39999,paid,excluded-marker\n",
            "2,110000,99999,success,excluded-marker\n",
            "2,200000,200000,failed,excluded-marker\n",
            "3,190000,180000,success,excluded-marker\n",
            "4,290000,280000,1,excluded-marker\n",
        ),
    );
    assert!(output.contains("合计 3799.99 元"), "{output}");
    assert!(output.contains("3 人中有 2 人"), "{output}");
    assert!(output.contains("第 6 行"));
    assert!(!output.contains("试算"));
    assert!(!output.contains("excluded-marker"));
}
#[test]
fn decimal_yuan_exact_and_only_unambiguous_rows() {
    let output = audit(
        "提现记录",
        concat!(
            "用户ID,提现状态,实际到账金额（元）,币种\n",
            "001,成功,999.9900,CNY\n",
            "001,成功,0.01,CNY\n",
            "002,成功,1800.001,CNY\n",
            "003,成功,1000.00,USD\n",
            ",成功,2000.00,CNY\n",
            "004,成功,9007199254740993.07,CNY\n",
        ),
    );
    assert!(output.contains("2 人中有 2 人"), "{output}");
    assert!(output.contains("合计 9007199254741993.07 元"), "{output}");
    assert!(output.contains("已排除 3 条"));
}
#[test]
fn numeric_codes_ambiguous_or_missing_amount_never_assert_success() {
    let output = audit("withdraw", "uid,status,real_money\n1,1,5000\n2,2,8000\n");
    assert!(output.contains("状态码映射"));
    assert!(!output.contains("合计 0.00"));
    assert!(!output.contains("达到"));
    let output = audit("withdraw", "uid,status,amount,fee\n1,success,5000,2\n");
    assert!(output.contains("未使用申请金额"));
    assert!(!output.contains("达到"));
    let output = audit(
        "withdraw",
        "uid,status,actual_money,real_amount\n1,success,5000,8000\n",
    );
    assert!(output.contains("无法唯一确定"));
    assert_eq!(
        audit("orders", "uid,status,actual_money\n1,success,5000\n"),
        ""
    );
}
#[test]
fn inferred_units_must_be_labeled() {
    let decimal = audit(
        "cash_out",
        "uid,status,actualMoney\n1,success,800\n1,success,200.01\n",
    );
    assert!(decimal.contains("按元试算"), "{decimal}");
    assert!(decimal.contains("合计 1000.01 元"));
    let integer = audit(
        "withdraw",
        "uid,status,net_amount\n1,成功,80000\n1,成功,20000\n",
    );
    assert!(integer.contains("按分试算"));
    assert!(integer.contains("合计 1000.00 元"));
}
#[test]
fn review_in_progress_keeps_original_row_numbers() {
    let output = audit(
        "申请审核表",
        concat!(
            "id,审核状态,姓名,token\n",
            "1,已通过,张三,excluded-marker\n",
            "2,审核中,李四,excluded-marker\n",
            "3,待审核,王五,excluded-marker\n",
            "4,0,赵六,excluded-marker\n",
            "5,in_review,Alex Cole,excluded-marker\n",
        ),
    );
    assert!(output.contains("记录有 2 条"), "{output}");
    assert!(output.contains("第 2 行　李四"));
    assert!(output.contains("第 5 行　Alex Cole"));
    for excluded in ["张三", "赵六", "王五", "excluded-marker"] {
        assert!(!output.contains(excluded));
    }
    assert!(output.contains("1 条状态无法确认"));
}
#[test]
fn never_use_login_name_as_person_name() {
    let output = audit(
        "shop_review",
        "username,status\nexcluded-marker,reviewing\n",
    );
    assert!(output.contains("未确认业务姓名"));
    assert!(!output.contains("excluded-marker"));
}

#[test]
fn review_requires_unambiguous_business_name() {
    let out = audit("applications", "true_name,review_status\n示例甲,审核中\n");
    assert!(out.contains("第 1 行　示例甲"));
    let csv = "full_name,real_name,name,review_status\n示例甲,示例乙,示例丙,审核中\n";
    let out = audit("applications", csv);
    assert!(out.contains("未确认业务姓名") && !out.contains("示例"));
    assert_eq!(audit("admin_review", csv), "");
    let out = audit("applications", "true_name,review_status\n示例甲,7\n");
    assert!(out.contains("尚无可确认") && !out.contains("0 条") && !out.contains("示例甲"));
}

#[test]
fn sql_dump_business_comments_may_prove_numeric_codes() {
    let sql = r#"
      CREATE TABLE wallet_withdraw (
        id INT,
        member_id INT,
        amount DECIMAL(12,2) COMMENT '实际到账金额（元）',
        status INT COMMENT '状态：0-未处理，3-成功，5-已拒绝'
      );
      INSERT INTO wallet_withdraw VALUES (1,9,800,3),(2,9,200,3),(3,9,5000,5);
      CREATE TABLE fast_review (name TEXT, status INT COMMENT '审核状态：0=未处理,1=审核中,2=审核通过');
      INSERT INTO fast_review VALUES ('测试甲',1),('测试乙',2);
      CREATE TABLE wrong_withdraw (uid INT,actual_amount INT,status INT COMMENT '0=成功,0=待处理');
      INSERT INTO wrong_withdraw VALUES (5,60000,0);
    "#;
    let db = Database::open("sample.sql", sql.as_bytes().to_vec()).unwrap();
    let text = db.audit("wallet_withdraw").join("\n");
    assert!(text.contains("3 标为提现成功"), "{text}");
    assert!(text.contains("合计 1000.00 元"));
    assert!(!text.contains("试算"));
    let text = db.audit("fast_review").join("\n");
    assert!(text.contains("第 1 行　测试甲"), "{text}");
    assert!(!text.contains("测试乙"));
    assert!(!db.audit("wrong_withdraw").join("\n").contains("达到"));
}
