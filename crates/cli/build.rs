fn main() {
    println!("cargo:rerun-if-changed=../../assets/XYZ.ico");
    println!("cargo:rerun-if-changed=cli.rc");
    embed_resource::compile("cli.rc", embed_resource::NONE)
        .manifest_required()
        .unwrap();
}
